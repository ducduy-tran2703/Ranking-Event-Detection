"""Cào bù Dân Trí một lần cho một khoảng ngày, từ danh sách URL sitemap đã lưu, KHÔNG sửa mã cào.

    uv run --env-file .env --group embed python -X utf8 Cluster/backfill_dantri.py --since 2026-12-03 --until 2026-12-07 --dry-run
    uv run --env-file .env --group embed python -X utf8 Cluster/backfill_dantri.py --since 2026-12-03 --until 2026-12-07

Vì sao cần: discovery của crawler không đọc được sitemap mới của Dân Trí (regex tên file phân biệt hoa thường, bộ lọc ngày
chờ mốc 14 chữ số trong khi URL có 17). Phần tải và tách bài vẫn đúng. Lượt dò 08/12/2026 đã lưu URL sitemap (đọc bằng
regex sửa) vào data/backfill/dantri_sitemap_urls.json, mỗi phần tử [url, chuyên mục].

Cách làm, giống Cluster/backfill.py: gieo các URL trong khoảng ngày vào data/state/dantri.json bằng SourceState.add
(y như discovery thêm link), rồi gọi Pipeline.run_source qua backfill.run_one. Crawler tự tải từng bài (robots.txt, giãn cách
4 s của Dân Trí, User-Agent trung thực, dừng khi bị chặn/chuyển hướng), lọc chuyên mục thời sự không phải chính trị, xuất
jobs/<job>/ và nạp Postgres. Discovery của Dân Trí vẫn chạy và báo lỗi "No matching sitemap" — lỗi đó được ghi vào stats,
không chặn bước tải. Chạy lại sau khi bị ngắt là an toàn (link đã biết không thêm lại, bài đã sạch không tải lại).
Chỉ dừng bằng Ctrl+C: tắt cứng bỏ qua bước xuất/nạp DB của job (docs/handoff/clust-pipeline.md).
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import threading
from datetime import UTC, date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "Cluster"))
from backfill import OUT, VN, blocked_marker, run_one, window_settings

from automation.state import SourceState

SOURCE = "dantri"
URLS = OUT / "dantri_sitemap_urls.json"
STAMP = re.compile(r"-(\d{17})\.htm")          # YYYYMMDDhhmmss + 3 số mili giây, giờ Việt Nam
log = logging.getLogger("backfill_dantri")


def urls_in_window(pairs: list, since: date, until: date) -> list[tuple[str, str]]:
    """[url, chuyên mục] có ngày đăng (theo mốc trong URL) trong [since, until], giữ thứ tự, bỏ trùng, bỏ URL không có mốc."""
    if until < since:
        raise ValueError(f"cửa sổ ngược: {since} > {until}")
    out, seen = [], set()
    for url, category in pairs:
        m = STAMP.search(url)
        if m is None or url in seen:
            continue
        stamp = m.group(1)
        day = date(int(stamp[:4]), int(stamp[4:6]), int(stamp[6:8]))
        if since <= day <= until:
            seen.add(url)
            out.append((url, category))
    return out


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", required=True, help="ngày đầu, giờ Việt Nam, YYYY-MM-DD")
    ap.add_argument("--until", required=True, help="ngày cuối (tính cả ngày), YYYY-MM-DD")
    ap.add_argument("--urls", type=Path, default=URLS)
    ap.add_argument("--no-db", action="store_true", help="không nạp Postgres")
    ap.add_argument("--dry-run", action="store_true", help="chỉ in kế hoạch, không gửi request, không gieo")
    a = ap.parse_args(argv)

    if blocked_marker(SOURCE).is_file():
        sys.exit(f"Dân Trí đã bị chặn ở lượt trước ({blocked_marker(SOURCE).name}) — dừng, báo người dùng")
    since, until = date.fromisoformat(a.since), date.fromisoformat(a.until)
    pairs = urls_in_window(json.loads(a.urls.read_text(encoding="utf-8")), since, until)
    cutoff = datetime.combine(since, datetime.min.time(), VN)
    settings = window_settings(cutoff, datetime.now(UTC), db_sink=not a.no_db)
    job_id = f"backfill-dantri-{a.since.replace('-', '')}-{a.until.replace('-', '')}-{datetime.now(VN):%Y%m%d-%H%M}"
    by_day: dict[str, int] = {}
    for url, _ in pairs:
        d = STAMP.search(url).group(1)[:8]
        by_day[d] = by_day.get(d, 0) + 1
    print(f"{len(pairs)} URL Dân Trí trong {since}..{until}: {by_day}\n"
          f"job {job_id} | data_dir {settings.data_dir} | max_article_age_days={settings.max_article_age_days} "
          f"db_sink={settings.db_sink} | giãn cách {settings.delays[SOURCE]} s → tối thiểu "
          f"{len(pairs) * settings.delays[SOURCE] / 60:.0f} phút")
    if a.dry_run or not pairs:
        return

    OUT.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.StreamHandler(), logging.FileHandler(OUT / f"{job_id}.log", encoding="utf-8")],
                        force=True)
    state = SourceState(settings.data_dir, SOURCE)
    before = len(state.articles)
    for url, category in pairs:
        state.add(url, category)
    log.info("gieo %d link mới vào %s (đã có %d)", len(state.articles) - before, state.path, before)
    stats = run_one(SOURCE, settings, {}, job_id, threading.Event())
    path = OUT / f"{job_id}.json"
    path.write_text(json.dumps({"since": a.since, "until": a.until, "job": job_id, "ket_qua": {SOURCE: stats}},
                               ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"Kết quả: {path}\n  {SOURCE}: {stats.get('status')}, sạch {stats.get('clean')}, loại {stats.get('rejected')}, "
          f"lỗi {stats.get('failed')}, db {stats.get('db')}")


if __name__ == "__main__":
    main()
