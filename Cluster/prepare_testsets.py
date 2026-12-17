"""Dựng thư mục tập test cho app duyệt (Cluster/review_app.py): data/test_sets/<tên>/{articles.jsonl, labels.csv}.

    uv run --group embed python -X utf8 Cluster/prepare_testsets.py vims
    uv run --group embed python -X utf8 Cluster/prepare_testsets.py gold_1415      # cần data/gold_clusters/v1 (tải từ R2)

Chỉ ĐỌC dữ liệu nguồn, chỉ GHI vào data/test_sets/. Thư mục đã có bản duyệt (labels_reviewed.csv) thì từ chối ghi đè đề
xuất để không làm lệch công duyệt. Bộ tháng 12 do bước đề xuất cụm tạo trực tiếp (giai đoạn 3), không qua script này.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data/test_sets"


def _write(name: str, articles: list[dict], labels: list[tuple[str, str, str]]) -> Path:
    d = OUT / name
    if (d / "labels_reviewed.csv").is_file():
        sys.exit(f"{d} đã có labels_reviewed.csv (đang/đã duyệt) — không ghi đè. Đổi tên thư mục cũ nếu muốn dựng lại.")
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "articles.jsonl", "w", encoding="utf-8") as f:
        f.writelines(json.dumps(a, ensure_ascii=False) + "\n" for a in articles)
    with open(d / "labels.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cluster_id", "article_id", "status"])
        w.writerows(labels)
    print(f"{d}: {len(articles)} bài, {len({c for c, _, _ in labels})} cụm")
    return d


def vims() -> Path:
    """VIMS: giờ đăng là giả (xáo, cách 2 phút — xem experiments/.../vims_to_silver.py); nhãn = cluster_label gốc."""
    src = ROOT / "outputs/news_event_streaming/vims"
    with open(src / "vims_silver.jsonl", encoding="utf-8") as f:
        arts = [json.loads(line) for line in f if line.strip()]
    with open(src / "vims_gold.csv", encoding="utf-8-sig") as f:
        gold = {r["article_id"]: r["cluster_label"] for r in csv.DictReader(f)}
    keep = ("article_id", "title", "sapo", "source", "published_at", "url")
    return _write("vims", [{k: a.get(k, "") for k in keep} for a in arts],
                  [(f"v{gold[a['article_id']]}", a["article_id"], "") for a in arts])


def gold_1415() -> Path:
    """Tập vàng 14–15/09/2026 (Claude đề xuất + kiểm, `gold_clusters_v2.csv`); `confidence = thấp` → status u, bài loại → x."""
    src = ROOT / "data/gold_clusters/v1"
    if not (src / "articles.jsonl").is_file():
        sys.exit(f"Thiếu {src}/articles.jsonl — tải tập vàng từ R2 (chỉ đọc) trước, xem docs/tong-hop.md mục 10.2.")
    with open(src / "articles.jsonl", encoding="utf-8") as f:
        raw = [json.loads(line) for line in f if line.strip()]
    arts = [{"article_id": a["id"], "title": a.get("title", ""), "sapo": a.get("sapo", ""), "source": a.get("source", ""),
             "published_at": a.get("t", ""), "content_text": a.get("body", "")} for a in raw]
    with open(src / "gold_clusters_v2.csv", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    labels = []
    for r in rows:
        cid = r["cluster_id"]
        unsure = (r.get("confidence") or "").strip().lower() == "thấp"     # file thật không có cột `unsure`
        status = "x" if cid.strip().lower() in {"x", "loai", "excluded"} else ("u" if unsure else "")
        labels.append((f"x-{r['article_id'][:8]}" if status == "x" else cid, r["article_id"], status))
    return _write("gold_1415", arts, labels)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("name", choices=["vims", "gold_1415"])
    a = ap.parse_args(argv)
    {"vims": vims, "gold_1415": gold_1415}[a.name]()


if __name__ == "__main__":
    main()
