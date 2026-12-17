"""Xuất bài sạch trong một cửa sổ thời gian (data/clean_silver/<báo>/*.json của crawler) ra một file JSONL Silver.

    uv run --group embed python -X utf8 Cluster/export_window.py --since 2026-11-28 --until 2026-12-08

Đầu ra data/backfill/window_<since>_<until>.jsonl (sắp theo giờ đăng, mỗi article_id một dòng) dùng cho khung replay
(experiments/news_event_streaming --dataset) và cho bước đề xuất bộ test tháng 12. In số bài theo báo × ngày.
Chỉ ĐỌC data/clean_silver; mốc là giờ Việt Nam, khoảng [since, until).
"""
from __future__ import annotations

import argparse
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
VN = ZoneInfo("Asia/Ho_Chi_Minh")


def published(rec: dict) -> datetime:
    t = datetime.fromisoformat(rec["published_at"])
    return t if t.tzinfo else t.replace(tzinfo=VN)


def collect(clean_dir: Path, since: datetime, until: datetime) -> list[dict]:
    rows: dict[str, dict] = {}
    for path in sorted(clean_dir.glob("*/*.json")):
        rec = json.loads(path.read_text(encoding="utf-8"))
        if since <= published(rec) < until:
            rec["source"] = str(rec.get("source") or "").strip().lower()   # hợp đồng 5.3: viết thường (crawler ghi QDND…)
            rows.setdefault(rec["article_id"], rec)
    return sorted(rows.values(), key=lambda r: (published(r), r["article_id"]))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", required=True)
    ap.add_argument("--until", required=True)
    ap.add_argument("--clean-dir", type=Path, default=ROOT / "data/clean_silver")
    a = ap.parse_args(argv)
    since, until = (datetime.fromisoformat(x).replace(tzinfo=VN) for x in (a.since, a.until))
    rows = collect(a.clean_dir, since, until)
    out = ROOT / f"data/backfill/window_{a.since}_{a.until}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    days = sorted({published(r).astimezone(VN).strftime("%m-%d") for r in rows})
    by = Counter((r["source"], published(r).astimezone(VN).strftime("%m-%d")) for r in rows)
    print(f"{out}: {len(rows)} bài")
    print(f"{'báo':12s} " + " ".join(f"{d:>5s}" for d in days) + "   tổng")
    for s in sorted({r["source"] for r in rows}):
        print(f"{s:12s} " + " ".join(f"{by[s, d]:5d}" for d in days) + f" {sum(by[s, d] for d in days):6d}")
    print(f"{'TỔNG':12s} " + " ".join(f"{sum(by[s, d] for s in {r['source'] for r in rows}):5d}" for d in days))


if __name__ == "__main__":
    main()
