"""Lệnh `python -m eventrank.ingest images …` — tách ảnh bài báo, ghi `article_images` (migration 012).

    images from-bronze [--source S] [--limit N] [--rescan]
        Quét data/bronze/<source>/<article_id>.json (thư mục gốc: CRAWLER_DATA_DIR, mặc định data/). Chỉ bài có
        trong bảng `articles`; bỏ bài đã quét (trừ --rescan). Không mạng. method = 'bronze'.
    images fetch-pages --source S [--limit N] [--retry-failed]
        Bài CHƯA quét (thường là bài lịch sử nhập từ Silver, không có HTML) → GET lại trang bài qua PoliteClient
        (User-Agent trung thực, robots.txt, ≥ 2 s/domain) → `extract_page_images`. method = 'page'. 404/410, lỗi mạng,
        5xx hết lượt thử → dòng quét status = failed (không tải lại, trừ `--retry-failed`: quét lại cả bài failed).
        Một 403 lẻ → KHÔNG ghi dòng quét (lần chạy sau thử lại). Báo chặn (403 liên tiếp) / robots cấm → DỪNG, báo
        người dùng, KHÔNG vượt chặn.
    images status
        Mỗi báo: số bài, đã quét, có ảnh, lỗi, tổng số ảnh.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import psycopg

from eventrank.common import db
from eventrank.ingest import image_sink
from eventrank.ingest.fetch import (
    DomainBlocked,
    FetchError,
    Forbidden,
    PoliteClient,
    RobotsDisallowed,
)
from eventrank.ingest.images import SOURCES, extract_page_images

PAGE_GONE = {404, 410}


class ImagesCliError(RuntimeError):
    pass


def data_dir() -> Path:
    """Gốc dữ liệu crawler như automation/config.py: CRAWLER_DATA_DIR hoặc <repo>/data."""
    raw = os.environ.get("CRAWLER_DATA_DIR", "").strip()
    return (Path(raw) if raw else db.ROOT / "data").resolve()


def _require_tables(conn: psycopg.Connection) -> None:
    if not image_sink.tables_exist(conn):
        raise ImagesCliError("Thiếu bảng article_images — chạy `make db-migrate` (migration 012) trước")


def _save(conn: psycopg.Connection, aid: str, images, method: str, c: Counter, status: str = "ok",
          error: str | None = None) -> int:
    """`replace_article_images` không để một bài hỏng (URL lạ vi phạm CHECK…) dừng cả lô: lỗi DB → ghi bài đó
    `failed` (kèm lỗi) rồi chạy tiếp. Trả số ảnh đã ghi."""
    try:
        return image_sink.replace_article_images(conn, aid, images, method, status, error)
    except psycopg.Error as e:
        if status != "ok":
            raise
        image_sink.replace_article_images(conn, aid, [], method, "failed", f"ghi DB lỗi: {type(e).__name__}: {e}")
        c["failed"] += 1
        c["db_errors"] += 1
        return -1


# ---------------------------------------------------------------------- from-bronze
def scan_bronze(conn: psycopg.Connection, root: Path, sources: list[str], *, limit: int | None = None,
                rescan: bool = False, log: Callable[[str], None] = print) -> Counter:
    """Quét Bronze trong `root/bronze/<source>/`. Trả bộ đếm: scanned, with_images, images, failed, no_html,
    not_in_db, skipped (đã quét)."""
    c: Counter = Counter()
    for source in sources:
        folder = root / "bronze" / source
        if not folder.is_dir():
            continue
        known = image_sink.known_article_ids(conn, source)
        done = set() if rescan else image_sink.scanned_ids(conn, source)
        n_src = 0
        t0 = time.perf_counter()
        for path in sorted(folder.glob("*.json")):
            if limit is not None and c["scanned"] >= limit:
                break
            aid = path.stem
            if aid not in known:
                c["not_in_db"] += 1
                continue
            if aid in done:
                c["skipped"] += 1
                continue
            try:
                bronze = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                image_sink.replace_article_images(conn, aid, [], "bronze", "failed", f"đọc Bronze lỗi: {e}")
                c["failed"] += 1
                c["scanned"] += 1
                continue
            html = bronze.get("raw_html") or ""
            if not html.strip():
                image_sink.replace_article_images(conn, aid, [], "bronze", "no_html")
                c["no_html"] += 1
                c["scanned"] += 1
                continue
            try:
                images = extract_page_images(source, html, bronze.get("url"))
            except Exception as e:  # noqa: BLE001 - một bài hỏng không dừng cả lô
                image_sink.replace_article_images(conn, aid, [], "bronze", "failed",
                                                  f"{type(e).__name__}: {e}")
                c["failed"] += 1
                c["scanned"] += 1
                continue
            n = _save(conn, aid, images, "bronze", c)
            c["scanned"] += 1
            if n < 0:
                continue
            c["images"] += n
            c["with_images"] += n > 0
            n_src += 1
        if n_src:
            log(f"  {source}: quét {n_src} bài trong {time.perf_counter() - t0:.1f} s")
    return c


def cmd_from_bronze(conn: psycopg.Connection, a: argparse.Namespace) -> int:
    _require_tables(conn)
    root = data_dir()
    if not (root / "bronze").is_dir():
        raise ImagesCliError(f"Không thấy thư mục bronze/ trong {root} (đặt CRAWLER_DATA_DIR)")
    sources = [a.source] if a.source else list(SOURCES)
    c = scan_bronze(conn, root, sources, limit=a.limit, rescan=a.rescan, log=lambda m: print(m, flush=True))
    print(f"from-bronze: quét {c['scanned']} bài, có ảnh {c['with_images']}, {c['images']} ảnh; "
          f"lỗi {c['failed']}, không có HTML {c['no_html']}; bỏ qua đã quét {c['skipped']}, "
          f"không có trong DB {c['not_in_db']}")
    return 0


# ---------------------------------------------------------------------- fetch-pages
def fetch_pages(conn: psycopg.Connection, source: str, client: PoliteClient, *, limit: int | None = None,
                retry_failed: bool = False, log: Callable[[str], None] = print) -> Counter:
    """Tải lại trang của bài chưa quét (`retry_failed`: cả bài đã quét mà status = failed). Bộ đếm: fetched,
    with_images, images, failed, gone, forbidden (403 lẻ, không ghi dòng quét → lần sau thử lại); `blocked` = 1 khi
    dừng vì báo chặn / robots cấm (dừng ngay, không thử bài khác)."""
    c: Counter = Counter()
    for aid, url in image_sink.unscanned_articles(conn, source, limit, include_failed=retry_failed):
        try:
            resp = client.get(url)
        except (DomainBlocked, RobotsDisallowed) as e:
            log(f"DỪNG {source}: {e}")
            c["blocked"] = 1
            break
        except Forbidden as e:
            # 403 lẻ: chưa chắc bị chặn → không ghi dòng quét. 403 lần nữa liên tiếp → DomainBlocked → dừng ở trên.
            log(f"  {url} → 403 ({e}); để lần sau thử lại")
            c["forbidden"] += 1
            continue
        except FetchError as e:
            image_sink.replace_article_images(conn, aid, [], "page", "failed", str(e))
            c["failed"] += 1
            continue
        c["fetched"] += 1
        if resp.status_code != 200:
            image_sink.replace_article_images(conn, aid, [], "page", "failed", f"HTTP {resp.status_code}")
            c["gone" if resp.status_code in PAGE_GONE else "failed"] += 1
            continue
        try:
            images = extract_page_images(source, resp.text, str(resp.url))
        except Exception as e:  # noqa: BLE001
            image_sink.replace_article_images(conn, aid, [], "page", "failed", f"{type(e).__name__}: {e}")
            c["failed"] += 1
            continue
        n = _save(conn, aid, images, "page", c)
        if n < 0:
            continue
        c["images"] += n
        c["with_images"] += n > 0
        log(f"  {url} → {n} ảnh")
    return c


def cmd_fetch_pages(conn: psycopg.Connection, a: argparse.Namespace) -> int:
    _require_tables(conn)
    with PoliteClient() as client:
        c = fetch_pages(conn, a.source, client, limit=a.limit, retry_failed=a.retry_failed,
                        log=lambda m: print(m, flush=True))
        n_req = client.n_requests
    print(f"fetch-pages {a.source}: tải {c['fetched']} trang ({n_req} request kể cả robots.txt), có ảnh "
          f"{c['with_images']}, {c['images']} ảnh; 404/410 {c['gone']}, lỗi {c['failed']}, 403 lẻ (thử lại sau) "
          f"{c['forbidden']}")
    if c["blocked"]:
        print("BÁO CHẶN / robots.txt cấm: đã dừng. Báo người dùng, KHÔNG tìm cách vượt chặn.", file=sys.stderr)
        return 2
    return 0


# ---------------------------------------------------------------------- status
def format_status(rows: list[dict]) -> str:
    head = f"{'báo':<12} {'số bài':>7} {'đã quét':>8} {'có ảnh':>7} {'%có ảnh':>8} {'lỗi':>5} {'0 HTML':>7} {'số ảnh':>7}"
    lines = [head, "-" * len(head)]
    tot = Counter()
    for r in rows:
        pct = f"{100 * r['n_with_images'] / r['n_scanned']:.0f}%" if r["n_scanned"] else "-"
        lines.append(f"{r['source']:<12} {r['n_articles']:>7} {r['n_scanned']:>8} {r['n_with_images']:>7} "
                     f"{pct:>8} {r['n_failed']:>5} {r['n_no_html']:>7} {r['n_images']:>7}")
        tot.update({k: v for k, v in r.items() if k != "source"})
    pct = f"{100 * tot['n_with_images'] / tot['n_scanned']:.0f}%" if tot["n_scanned"] else "-"
    lines.append(f"{'TỔNG':<12} {tot['n_articles']:>7} {tot['n_scanned']:>8} {tot['n_with_images']:>7} "
                 f"{pct:>8} {tot['n_failed']:>5} {tot['n_no_html']:>7} {tot['n_images']:>7}")
    return "\n".join(lines)


def cmd_status(conn: psycopg.Connection, a: argparse.Namespace) -> int:
    _require_tables(conn)
    print(format_status(image_sink.status_rows(conn)))
    return 0


def add_parser(sub: argparse._SubParsersAction, common: argparse.ArgumentParser) -> None:
    s = sub.add_parser("images", help="ảnh bài báo: from-bronze | fetch-pages | status")
    isub = s.add_subparsers(dest="images_command", required=True)
    p = isub.add_parser("from-bronze", parents=[common], help="tách ảnh từ data/bronze (không mạng)")
    p.add_argument("--source", choices=SOURCES, default=None)
    p.add_argument("--limit", type=int, default=None, help="dừng sau N bài đã quét")
    p.add_argument("--rescan", action="store_true", help="quét lại cả bài đã có dòng quét")
    p.set_defaults(fn=cmd_from_bronze)
    p = isub.add_parser("fetch-pages", parents=[common],
                        help="tải lại trang của bài chưa quét (PoliteClient, ≥ 2 s/domain)")
    p.add_argument("--source", choices=SOURCES, required=True)
    p.add_argument("--limit", type=int, default=None, help="số bài tối đa (lát thử: 3)")
    p.add_argument("--retry-failed", action="store_true", help="quét lại cả bài đã quét mà status = failed")
    p.set_defaults(fn=cmd_fetch_pages)
    p = isub.add_parser("status", parents=[common], help="số bài đã quét / có ảnh theo báo")
    p.set_defaults(fn=cmd_status)
