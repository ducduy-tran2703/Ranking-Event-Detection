"""Ghi ảnh bài báo vào Postgres (bảng `article_images`, `article_image_scans` — migration 012_article_images.sql).

`replace_article_images` idempotent: trong MỘT transaction xoá ảnh cũ của bài, chèn danh sách mới, upsert dòng
quét. Chạy lại cùng dữ liệu → cùng trạng thái. KHÔNG chạm bảng `articles` (content_hash/updated_at giữ nguyên:
worker không xử lý lại bài chỉ vì ảnh).
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

import psycopg

from eventrank.ingest.images import EXTRACTOR_VERSION, MAX_IMAGES, ArticleImage, normalize_url

METHODS = ("bronze", "page", "crawler")
STATUSES = ("ok", "failed", "no_html")


def _as_image(x: ArticleImage | Mapping[str, Any], pos: int) -> ArticleImage | None:
    if isinstance(x, ArticleImage):
        url, caption, alt = x.url, x.caption, x.alt
    else:
        url, caption, alt = x.get("url"), x.get("caption"), x.get("alt")
    url = normalize_url(url)
    if url is None:
        return None
    return ArticleImage(position=pos, url=url, caption=caption or None, alt=alt or None)


def _clean(images: Iterable[ArticleImage | Mapping[str, Any]]) -> list[ArticleImage]:
    """Đánh lại position 0..n-1 theo thứ tự đưa vào, bỏ URL không phải https, bỏ trùng, tối đa MAX_IMAGES."""
    out: list[ArticleImage] = []
    seen: set[str] = set()
    for x in images:
        im = _as_image(x, len(out))
        if im is None or im.url in seen:
            continue
        seen.add(im.url)
        out.append(im)
        if len(out) >= MAX_IMAGES:
            break
    return out


def replace_article_images(conn: psycopg.Connection, article_id: str,
                           images: Sequence[ArticleImage | Mapping[str, Any]], method: str, status: str = "ok",
                           error: str | None = None, *,
                           extractor_version: str = EXTRACTOR_VERSION) -> int:
    """Thay toàn bộ ảnh của một bài + ghi lần quét. Trả số ảnh đã ghi. status != ok → không ghi ảnh nào (xoá
    ảnh cũ chỉ khi status = ok: lần tải lỗi không được xoá ảnh đã có)."""
    if method not in METHODS:
        raise ValueError(f"method phải thuộc {METHODS}: {method!r}")
    if status not in STATUSES:
        raise ValueError(f"status phải thuộc {STATUSES}: {status!r}")
    clean = _clean(images) if status == "ok" else []
    with conn.transaction(), conn.cursor() as cur:
        if status == "ok":
            cur.execute("DELETE FROM article_images WHERE article_id = %s", (article_id,))
            if clean:
                cur.executemany(
                    "INSERT INTO article_images (article_id, position, url, caption, alt) VALUES (%s, %s, %s, %s, %s)",
                    [(article_id, im.position, im.url, im.caption, im.alt) for im in clean])
        n = len(clean) if status == "ok" else cur.execute(
            "SELECT count(*) FROM article_images WHERE article_id = %s", (article_id,)).fetchone()[0]
        cur.execute(
            """INSERT INTO article_image_scans (article_id, method, extractor_version, n_images, status, error)
               VALUES (%s, %s, %s, %s, %s, %s)
               ON CONFLICT (article_id) DO UPDATE SET method = EXCLUDED.method,
                   extractor_version = EXCLUDED.extractor_version, n_images = EXCLUDED.n_images,
                   status = EXCLUDED.status, error = EXCLUDED.error, scanned_at = now()""",
            (article_id, method, extractor_version, n, status, (error or None) and error[:500]))
    return len(clean)


def tables_exist(conn: psycopg.Connection) -> bool:
    return bool(conn.execute("SELECT to_regclass('public.article_images') IS NOT NULL "
                             "AND to_regclass('public.article_image_scans') IS NOT NULL").fetchone()[0])


def known_article_ids(conn: psycopg.Connection, source: str | None = None) -> set[str]:
    if source:
        return {r[0] for r in conn.execute("SELECT article_id FROM articles WHERE source = %s", (source,))}
    return {r[0] for r in conn.execute("SELECT article_id FROM articles")}


def scanned_ids(conn: psycopg.Connection, source: str | None = None) -> set[str]:
    sql = "SELECT s.article_id FROM article_image_scans s"
    if source:
        sql += " JOIN articles a USING (article_id) WHERE a.source = %s"
        return {r[0] for r in conn.execute(sql, (source,))}
    return {r[0] for r in conn.execute(sql)}


def unscanned_articles(conn: psycopg.Connection, source: str, limit: int | None = None, *,
                       include_failed: bool = False) -> list[tuple[str, str]]:
    """(article_id, url) của các bài CHƯA có dòng quét (`include_failed`: thêm bài có dòng quét status = failed),
    mới nhất trước."""
    cond = "(s.article_id IS NULL OR s.status = 'failed')" if include_failed else "s.article_id IS NULL"
    sql = ("SELECT a.article_id, a.url FROM articles a LEFT JOIN article_image_scans s USING (article_id) "
           f"WHERE a.source = %s AND {cond} ORDER BY a.published_at DESC, a.article_id")
    params: tuple[Any, ...] = (source,)
    if limit is not None:
        sql += " LIMIT %s"
        params += (limit,)
    return [(r[0], r[1]) for r in conn.execute(sql, params)]


def status_rows(conn: psycopg.Connection) -> list[dict[str, Any]]:
    """Mỗi báo: số bài, đã quét, có ảnh, lỗi, chưa có HTML, tổng số ảnh."""
    rows = conn.execute("""
        SELECT a.source, count(*) AS n_articles,
               count(s.article_id) AS n_scanned,
               count(*) FILTER (WHERE s.n_images > 0) AS n_with_images,
               count(*) FILTER (WHERE s.status = 'failed') AS n_failed,
               count(*) FILTER (WHERE s.status = 'no_html') AS n_no_html,
               coalesce(sum(s.n_images), 0) AS n_images
        FROM articles a LEFT JOIN article_image_scans s USING (article_id)
        GROUP BY a.source ORDER BY a.source""").fetchall()
    keys = ("source", "n_articles", "n_scanned", "n_with_images", "n_failed", "n_no_html", "n_images")
    return [dict(zip(keys, r)) for r in rows]
