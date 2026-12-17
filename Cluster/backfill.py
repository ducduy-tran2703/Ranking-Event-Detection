"""Cào bù một lần cho cửa sổ quá khứ (bộ test tháng 12): gieo URL theo độ sâu đã đo rồi để crawler tải như thường.

    uv run --env-file .env --group embed python -X utf8 Cluster/backfill.py --since 2026-11-28 --dry-run
    uv run --env-file .env --group embed python -X utf8 Cluster/backfill.py --since 2026-11-28

KHÔNG sửa mã cào. Mỗi báo một luồng:
1. Báo đọc trang chuyên mục: đọc đúng `do_sau` trang (tối thiểu 2) của từng chuyên mục theo file đo
   (Cluster/backfill_probe.py), thêm link vào data/state/<báo>.json bằng SourceState.add — y như discovery thêm link.
   QĐND (sitemap ngày): không gieo; crawler tự quét từ mốc nhờ initial_lookback_hours.
2. Chờ một khoảng giãn cách, rồi gọi Pipeline.run_source: discovery chạy chế độ tăng dần (dừng sau 2 trang toàn
   link đã biết), tải từng bài (SourceClient: robots.txt, giãn cách 2 s, User-Agent trung thực, dừng khi bị chặn
   hoặc bị chuyển hướng), lọc bài cũ hơn mốc (max_article_age_days), xuất jobs/<job>/ và nạp Postgres (db_sink).
Dùng chung thư mục data/ với crawler chạy thật, nên crawler chạy sau tiếp tục tăng dần từ trạng thái này.
Chạy lại sau khi bị ngắt là an toàn: link đã biết không thêm lại, bài đã sạch không tải lại.
Dân Trí bị loại theo quyết định 08/12/2026 (crawler hiện không đọc được sitemap mới của Dân Trí).
Cạm bẫy Windows (gặp thật 08/12): `os.replace` trong automation/storage.py thỉnh thoảng ném `PermissionError [WinError 5]`
khi tiến trình khác đang mở data/state/<báo>.json. Bước gieo bắt lỗi, thử lại chuyên mục một lần; lỗi ở bước tải bài làm
run_source của báo đó dừng ("failed") → chạy lại lệnh này để làm tiếp. Luồng canh ghi stack khi một báo đứng yên > 5 phút.
"""
from __future__ import annotations

import argparse
import faulthandler
import json
import logging
import math
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "Cluster"))
from backfill_probe import categories, page_urls

from automation.config import Settings
from automation.http import CrawlStopped, SourceBlocked, SourceClient
from automation.pipeline import Pipeline
from automation.state import SourceState

VN = ZoneInfo("Asia/Ho_Chi_Minh")
OUT = ROOT / "data/backfill"
LISTING = ("baochinhphu", "nhandan", "tuoitre", "thanhnien", "vietnamnet", "vnexpress")
DEFAULT_SOURCES = (*LISTING, "qdnd")
MIN_PAGES = 2
STALL_SECONDS = 300
log = logging.getLogger("backfill")
progress: dict[str, tuple[float, str]] = {}         # báo → (lúc có tiến triển cuối, việc đang làm) — cho luồng canh


def mark(source: str, what: str) -> None:
    progress[source] = (time.monotonic(), what)


def watchdog(stop: threading.Event, done: set[str], dump: Path) -> None:
    """Báo nào đứng yên > STALL_SECONDS: ghi cảnh báo + stack MỌI luồng (faulthandler) để biết kẹt ở đâu, mỗi lần đứng một bản."""
    dumped: dict[str, float] = {}
    while not stop.wait(30):
        for source, (t, what) in list(progress.items()):
            if source in done or time.monotonic() - t < STALL_SECONDS or dumped.get(source) == t:
                continue
            dumped[source] = t
            log.warning("%s ĐỨNG YÊN %d s ở: %s — stack các luồng ghi vào %s", source, time.monotonic() - t, what, dump.name)
            with open(dump, "a", encoding="utf-8") as f:
                f.write(f"\n===== {datetime.now(VN):%H:%M:%S} {source} đứng ở: {what}\n")
                f.flush()
                faulthandler.dump_traceback(file=f, all_threads=True)


def depths(probe: dict) -> dict[tuple[str, str], int]:
    """(báo, nhãn chuyên mục) → số trang cần đọc; tối thiểu MIN_PAGES phòng khi bước đo đánh giá thấp."""
    return {(r["bao"], c["chuyen_muc"]): max(MIN_PAGES, int(c["do_sau"]))
            for r in probe["ket_qua"] if r.get("trang_thai") == "ok" for c in r.get("chuyen_muc", [])}


def window_settings(cutoff: datetime, now: datetime, db_sink: bool) -> Settings:
    """Settings của crawler, chỉ nới hai giá trị cửa sổ cho đủ phủ từ mốc `cutoff`."""
    span = now - cutoff
    return Settings(initial_lookback_hours=math.ceil(span.total_seconds() / 3600),
                    max_article_age_days=math.ceil(span.total_seconds() / 86400), db_sink=db_sink)


def seed(source: str, settings: Settings, plan: dict[tuple[str, str], int], stop: threading.Event) -> dict:
    """Đọc trang chuyên mục theo kế hoạch, thêm link vào SourceState; trả số trang/link theo chuyên mục.
    Một chuyên mục lỗi (không phải bị chặn): in traceback, thử lại MỘT lần (link đã thêm không thêm lại), vẫn lỗi thì
    bỏ chuyên mục đó và ghi vào kết quả — không để một trang lỗi làm cả báo đứng im."""
    state = SourceState(settings.data_dir, source)
    client = SourceClient(source, settings, stop)
    summary = {}
    try:
        for key, cfg, label in categories(source):
            pages = plan.get((source, label))
            if pages is None:
                raise RuntimeError(f"{source}/{label}: không có trong file đo — chạy lại backfill_probe.py")
            before = len(state.articles)
            for attempt in (1, 2):
                read = 0
                try:
                    for page in range(1, pages + 1):
                        mark(source, f"gieo {label} trang {page}/{pages}")
                        urls = page_urls(source, client, key, cfg, page)
                        read += 1
                        if not urls:
                            break
                        for url in urls:
                            state.add(url, label)
                    summary[label] = {"trang": read, "link_moi": len(state.articles) - before}
                    break
                except (SourceBlocked, CrawlStopped):
                    raise
                except Exception as e:  # ghi lại, thử lại một lần rồi bỏ qua chuyên mục
                    log.exception("%s gieo %s lỗi ở trang %d (lần %d)", source, label, read + 1, attempt)
                    summary[label] = {"trang": read, "link_moi": len(state.articles) - before,
                                      "loi": f"{type(e).__name__}: {e}"[:300]}
            log.info("%s gieo %-22s %3d trang, %4d link mới%s", source, label, summary[label]["trang"],
                     summary[label]["link_moi"], " (LỖI, bỏ qua)" if "loi" in summary[label] else "")
    finally:
        client.close()
    return summary


def run_one(source: str, settings: Settings, plan: dict, job_id: str, stop: threading.Event) -> dict:
    pipe = Pipeline(settings, stop)
    last = {"t": 0.0, "phase": None}
    first_block: list[str] = []
    process = pipe.process_article

    def process_logged(*args, **kwargs):
        """Chỉ GHI LOG lý do chặn gốc (mã HTTP / chuyển hướng) rồi ném tiếp: pipeline giữ ngoại lệ CUỐI, các luồng khác ghi
        đè bằng "source paused after HTTP block" nên lần 08/12 mất mã gốc. Logic cào không đổi."""
        try:
            return process(*args, **kwargs)
        except SourceBlocked as exc:
            if "paused after HTTP block" not in str(exc):
                first_block.append(str(exc))
                log.error("%s LÝ DO CHẶN GỐC: %s", source, exc)
            raise

    pipe.process_article = process_logged

    def report(stats: dict) -> None:
        now = time.monotonic()
        mark(source, f"{stats.get('phase')} (đã xử lý {stats.get('processed')})")
        if stats.get("phase") != last["phase"] or now - last["t"] > 120:
            last.update(t=now, phase=stats.get("phase"))
            log.info("%s %s: phát hiện %s, đã xử lý %s (sạch %s, loại %s, lỗi %s)", source, stats.get("phase"),
                     stats.get("discovered"), stats.get("processed"), stats.get("clean"), stats.get("rejected"),
                     stats.get("failed"))

    seeded = {}
    marker = OUT / f"seeded_{source}_{job_id.split('-')[1]}.json"   # gieo xong rồi thì chạy lại không đọc lại trang
    try:
        if source in LISTING and marker.is_file():
            seeded = json.loads(marker.read_text(encoding="utf-8"))
            log.info("%s đã gieo ở lượt trước (%s) — bỏ qua bước gieo", source, marker.name)
        elif source in LISTING:
            seeded = seed(source, settings, plan, stop)
            if not any("loi" in v for v in seeded.values()):
                marker.write_text(json.dumps(seeded, ensure_ascii=False, indent=2), encoding="utf-8")
            time.sleep(settings.delays[source])        # client mới của run_source không biết request cuối của bước gieo
    except (SourceBlocked, CrawlStopped) as e:
        log.error("%s DỪNG ở bước gieo: %s", source, e)
        stats = {"status": "blocked" if isinstance(e, SourceBlocked) else "interrupted", "errors": [str(e)], "gieo": seeded}
    else:
        stats = pipe.run_source(source, job_id, report)
        stats["gieo"] = seeded
        if first_block:
            stats["ly_do_chan_goc"] = first_block[:3]
    log.info("%s XONG: %s", source, {k: stats.get(k) for k in ("status", "discovered", "processed", "clean", "rejected", "failed", "db")})
    if stats.get("errors"):
        log.warning("%s lỗi/lý do dừng: %s", source, stats["errors"][-5:])
    if stats.get("status") == "blocked":                # quy tắc: báo chặn/chuyển hướng → dừng, báo người dùng, không vượt
        blocked_marker(source).write_text(json.dumps({"job": job_id, "luc": datetime.now(VN).isoformat(),
                                                      "errors": stats.get("errors"),
                                                      "ly_do_chan_goc": stats.get("ly_do_chan_goc")},
                                                     ensure_ascii=False, indent=2),
                                          encoding="utf-8")
        log.error("%s BỊ CHẶN — đã ghi %s; lệnh này sẽ không chạy lại báo này nếu không có --allow-blocked",
                  source, blocked_marker(source).name)
    return stats


def blocked_marker(source: str) -> Path:
    return OUT / f"blocked_{source}.json"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", required=True, help="mốc đầu cửa sổ, giờ Việt Nam, YYYY-MM-DD")
    ap.add_argument("--probe", type=Path, help="file đo (mặc định: data/backfill/probe_*.json mới nhất)")
    ap.add_argument("--sources", nargs="*", default=list(DEFAULT_SOURCES))
    ap.add_argument("--no-db", action="store_true", help="không nạp Postgres")
    ap.add_argument("--dry-run", action="store_true", help="chỉ in kế hoạch, không gửi request")
    ap.add_argument("--allow-blocked", action="store_true",
                    help="chạy cả báo đã bị chặn ở lượt trước — CHỈ khi người dùng đã xem lý do và đồng ý")
    a = ap.parse_args(argv)
    blocked = [s for s in a.sources if blocked_marker(s).is_file()]
    if blocked and not a.allow_blocked:
        print(f"Bỏ qua báo đã bị chặn ở lượt trước (xem data/backfill/blocked_<báo>.json): {blocked}")
        a.sources = [s for s in a.sources if s not in blocked]

    cutoff = datetime.fromisoformat(a.since).replace(tzinfo=VN)
    probe_path = a.probe or max(OUT.glob("probe_*.json"), key=lambda p: p.stat().st_mtime)
    plan = depths(json.loads(probe_path.read_text(encoding="utf-8")))
    settings = window_settings(cutoff, datetime.now(UTC), db_sink=not a.no_db)
    job_id = f"backfill-{a.since.replace('-', '')}-{datetime.now(VN):%Y%m%d-%H%M}"   # phần thứ 2: khoá dấu đã gieo
    print(f"Mốc {cutoff:%Y-%m-%d %H:%M} | file đo {probe_path.name} | data_dir {settings.data_dir} | job {job_id}\n"
          f"initial_lookback_hours={settings.initial_lookback_hours} max_article_age_days={settings.max_article_age_days}"
          f" db_sink={settings.db_sink}")
    for s in a.sources:
        pages = {label: plan.get((s, label)) for _, _, label in categories(s)} if s in LISTING else {}
        print(f"  {s:12s} " + (f"{sum(v or 0 for v in pages.values())} trang chuyên mục: {pages}" if pages else "sitemap ngày"))
    if a.dry_run:
        return

    OUT.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(OUT / f"{job_id}.log", encoding="utf-8")],
                        force=True)                    # crawler/ đã gọi basicConfig lúc import
    stop, done, results = threading.Event(), set(), {}
    threading.Thread(target=watchdog, args=(stop, done, OUT / f"{job_id}_stacks.txt"), daemon=True).start()

    def guarded(source: str) -> dict:
        """Lỗi bất ngờ của một báo được in NGAY (không nằm im trong future tới khi các báo khác xong)."""
        try:
            return run_one(source, settings, plan, job_id, stop)
        except Exception as e:  # một báo hỏng không dừng các báo khác
            log.exception("%s HỎNG", source)
            return {"status": "failed", "errors": [f"{type(e).__name__}: {e}"[:300]]}
        finally:
            done.add(source)

    with ThreadPoolExecutor(max_workers=len(a.sources), thread_name_prefix="backfill") as ex:
        futures = {s: ex.submit(guarded, s) for s in a.sources}
        try:
            results = {s: f.result() for s, f in futures.items()}
        except KeyboardInterrupt:
            stop.set()
            raise
    stop.set()
    path = OUT / f"{job_id}.json"
    path.write_text(json.dumps({"since": a.since, "job": job_id, "ket_qua": results}, ensure_ascii=False, indent=2,
                               default=str), encoding="utf-8")
    print(f"Kết quả: {path}")
    for s, r in results.items():
        print(f"  {s:12s} {r.get('status')}: sạch {r.get('clean')}, loại {r.get('rejected')}, lỗi {r.get('failed')}, db {r.get('db')}"
              + (f" | {r['errors'][:2]}" if r.get("errors") else ""))


if __name__ == "__main__":
    main()
