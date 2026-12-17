"""Bản nháp gom cụm cho bộ test tháng 12: bài của MỘT ngày (giờ VN) → TF-IDF + agglo average-linkage.

    uv run --group embed python -X utf8 Cluster/draft_testset.py data/backfill/window_2026-11-28_2026-12-08.jsonl \
        --day 2026-12-06 --name thang12_0612

Ghi data/test_sets/<name>/articles.jsonl + labels_tfidf.csv (nháp). Nháp chỉ là điểm xuất phát để Claude đề xuất theo
quy tắc R1–R6 (docs/huong-dan-gan-4-muc.md) → labels.csv (kèm cột newsworthy) → người duyệt trong Cluster/review_app.py.
Vì sao TF-IDF: độc lập với CẢ HAI mô hình embedding và mọi phương pháp đang so (P0–P4), nên nháp không thiên vị bên nào.
Ngưỡng 0,15 chọn trên VIMS (tập độc lập; B-Cubed P 0,910 / R 0,962 / F1 0,935, 08/12/2026), không chỉnh trên tháng 12.
Từ chối ghi nếu thư mục đã có labels.csv hoặc labels_reviewed.csv (không đè công đề xuất/duyệt).
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import unicodedata
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
from sklearn.cluster import AgglomerativeClustering
from sklearn.feature_extraction.text import TfidfVectorizer

ROOT = Path(__file__).resolve().parents[1]
VN = ZoneInfo("Asia/Ho_Chi_Minh")
THRESHOLD = 0.15
KEEP = ("article_id", "title", "sapo", "source", "category", "published_at", "url", "content_text")


def day_articles(path: Path, day: str) -> list[dict]:
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                a = json.loads(line)
                t = datetime.fromisoformat(a["published_at"])
                if (t if t.tzinfo else t.replace(tzinfo=VN)).astimezone(VN).strftime("%Y-%m-%d") == day:
                    out.append({k: a.get(k, "") for k in KEEP})
    return out


def draft_labels(arts: list[dict], threshold: float = THRESHOLD) -> np.ndarray:
    text = [unicodedata.normalize("NFC", f"{a['title']} {a['sapo']}").lower() for a in arts]
    X = TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True).fit_transform(text)
    D = np.clip(1 - (X @ X.T).toarray(), 0, None)
    return AgglomerativeClustering(n_clusters=None, metric="precomputed", linkage="average",
                                   distance_threshold=1 - threshold).fit_predict(D)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("window", type=Path)
    ap.add_argument("--day", required=True, help="YYYY-MM-DD, giờ Việt Nam")
    ap.add_argument("--name", required=True)
    a = ap.parse_args(argv)
    d = ROOT / "data/test_sets" / a.name
    if (d / "labels.csv").is_file() or (d / "labels_reviewed.csv").is_file():
        sys.exit(f"{d} đã có đề xuất/bản duyệt — không ghi đè.")
    arts = day_articles(a.window, a.day)
    if not arts:
        sys.exit(f"Không có bài ngày {a.day} trong {a.window}")
    labels = draft_labels(arts)
    d.mkdir(parents=True, exist_ok=True)
    with open(d / "articles.jsonl", "w", encoding="utf-8") as f:
        f.writelines(json.dumps(x, ensure_ascii=False) + "\n" for x in arts)
    with open(d / "labels_tfidf.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cluster_id", "article_id"])
        w.writerows((f"d{lab:04d}", x["article_id"]) for lab, x in zip(labels, arts, strict=True))
    sizes = np.bincount(labels)
    print(f"{d}: {len(arts)} bài → {len(sizes)} cụm nháp; {int((sizes >= 2).sum())} cụm ≥ 2 bài, lớn nhất {sizes.max()}")


if __name__ == "__main__":
    main()
