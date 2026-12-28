"""
Lấy mẫu bài silver làm "hạt giống sự kiện" cho câu hỏi ngắn (Query NER v2).

- Chỉ lấy bài KHÔNG thuộc gold val/test (in_gold=False hoặc gold_split="train").
- Phân tầng theo 10 chuyên mục chuẩn, 26 bài/chuyên mục, trải đều theo ngày đăng.
- Bỏ bài trùng sự kiện: Jaccard âm tiết tiêu đề > 0,4 hoặc trùng >= 3 thực thể đầu bài với bài đã chọn.
- Xuất tiêu đề + sapo rút gọn + thực thể (dự đoán BamiBERT) ở đầu bài -> chỉ để người viết câu hỏi
  tham khảo; NHÃN câu hỏi được gắn lại theo guideline, không dùng nhãn silver.

Kết quả: data/query_v2/silver_briefs.jsonl
"""
import json
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SILVER_NER = ROOT / "data" / "silver_ner" / "entities_bamibert_20260929-1451-seed43.jsonl"
SILVER_DIR = ROOT / "data" / "silver"
OUT = ROOT / "data" / "query_v2" / "silver_briefs.jsonl"
PER_CAT = 26
SEED = 7
SYL = re.compile(r"\w+")


def syllables(s):
    return set(SYL.findall(s.lower()))


def main():
    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sapo = {}
    for f in SILVER_DIR.glob("*.jsonl"):
        for line in open(f, encoding="utf-8"):
            a = json.loads(line)
            sapo[a.get("article_id")] = (a.get("sapo") or "")[:300]

    pool = defaultdict(list)
    for line in open(SILVER_NER, encoding="utf-8"):
        a = json.loads(line)
        if a["in_gold"] and a["gold_split"] != "train":
            continue
        if not a["published_at"].startswith("2026-0"):
            continue
        head = []
        for e in a["entities"]:
            if e["start_char"] > 700:
                break
            if (e["text"], e["label"]) not in head:
                head.append((e["text"], e["label"]))
        if len(head) < 3:
            continue
        pool[a["standardized_category"]].append({
            "article_id": a["article_id"], "category": a["standardized_category"], "source": a["source"],
            "published_at": a["published_at"], "title": a["title"], "sapo": sapo.get(a["article_id"], ""),
            "entities": head[:10],
        })

    rng = random.Random(SEED)
    chosen = []
    for cat in sorted(pool):
        items = sorted(pool[cat], key=lambda x: x["published_at"])
        rng.shuffle(items)
        picked = []
        for it in items:
            ts = syllables(it["title"])
            ents = {t.lower() for t, _ in it["entities"][:5]}
            dup = False
            for p in chosen + picked:
                ps = syllables(p["title"])
                if len(ts & ps) / max(1, len(ts | ps)) > 0.4:
                    dup = True
                    break
                if len(ents & {t.lower() for t, _ in p["entities"][:5]}) >= 3:
                    dup = True
                    break
            if not dup:
                picked.append(it)
            if len(picked) >= PER_CAT:
                break
        chosen += sorted(picked, key=lambda x: x["published_at"])

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        for i, it in enumerate(chosen, 1):
            it["brief_id"] = f"sv{i:03d}"
            f.write(json.dumps(it, ensure_ascii=False) + "\n")
    print(f"[+] {len(chosen)} bài -> {OUT}")


if __name__ == "__main__":
    main()
