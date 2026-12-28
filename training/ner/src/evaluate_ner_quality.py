"""
================================================================================
ĐO CHẤT LƯỢNG BỘ NHÃN NER KHÔNG CẦN NHÃN TAY (docs/NER_GUIDELINE.md mục 8)
================================================================================
1. Chỉ số nội tại của một hoặc nhiều file (so sánh cạnh nhau, ví dụ v0 vs v2):
   - tỷ lệ lần xuất hiện bị bỏ sót của các thực thể phổ biến
   - số chuỗi mang > 1 nhãn, vi phạm blacklist, span > 10 từ, DOC không số hiệu, PER viết thường
   - mật độ thực thể / 100 từ theo chuyên mục, phân phối nhãn
2. Độ đồng thuận giữa 2 model (thay cho inter-annotator agreement):
   F1 khớp tuyệt đối (span + nhãn), F1 chỉ span, F1 theo từng nhãn.

Cách dùng:
  python src/evaluate_ner_quality.py data/labeling_v1/ner_gold_cleaned.jsonl data/labeling_v2/ner_gold_v2.jsonl
  python src/evaluate_ner_quality.py --pair qwen72 llama70
  python src/evaluate_ner_quality.py ... --only-ids-from data/labeling_v2/ner_gold_v2.jsonl   (so trên cùng tập bài)
================================================================================
"""

import sys
import json
import argparse
import statistics
from pathlib import Path
from collections import Counter, defaultdict

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

import re
from ner_common import (V2_DIR, apply_guideline_rules, standardize_category, _find_bounded, VALID_LABELS,
                        MAX_SPAN_WORDS, FINAL_STOPLIST, PER_INITIALS_RE)

FREQ_MIN_MENTIONS = 30


def load(path, only_ids=None):
    recs = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                r = json.loads(line)
                if only_ids is None or r["article_id"] in only_ids:
                    recs.append(r)
    return recs


def intrinsic_metrics(recs):
    m = {"articles": len(recs)}
    ents = [e for r in recs for e in r["entities"]]
    m["mentions"] = len(ents)
    m["labels"] = dict(Counter(e["label"] for e in ents).most_common())

    # 1a. bỏ sót toàn tập: tên riêng >= 2 âm tiết, viết hoa, được gán >= FREQ_MIN_MENTIONS lần
    #     mà vẫn có lần xuất hiện không nằm trong span nào (tránh chuỗi mơ hồ 1 âm tiết như "Anh", "Nam")
    text_labels = defaultdict(Counter)
    for e in ents:
        text_labels[e["text"]][e["label"]] += 1
    kept, _ = apply_guideline_rules([{"text": t, "label": c.most_common(1)[0][0]} for t, c in text_labels.items()])
    valid_texts = {k["text"] for k in kept}
    frequent = [t for t, c in text_labels.items()
                if sum(c.values()) >= FREQ_MIN_MENTIONS and len(t.split()) >= 2 and t[:1].isupper() and t in valid_texts]
    total = missed = 0
    missed_by = Counter()
    for r in recs:
        txt = r["full_text"]
        spans = [(e["start_char"], e["end_char"]) for e in r["entities"]]
        for t in frequent:
            p = _find_bounded(txt, t, 0)
            while p != -1:
                end = p + len(t)
                total += 1
                if not any(s <= p and end <= e for s, e in spans):
                    missed += 1
                    missed_by[t] += 1
                p = _find_bounded(txt, t, end)
    m["missed_rate_frequent"] = round(missed / total, 4) if total else None
    m["missed_top"] = dict(missed_by.most_common(10))

    # 1b. bỏ sót trong bài: chuỗi đã được gán >= 1 lần trong bài, các lần xuất hiện khác trong CÙNG bài bị sót
    tot_l, miss_l, arts = Counter(), Counter(), 0
    for r in recs:
        txt = r["full_text"]
        spans = [(e["start_char"], e["end_char"]) for e in r["entities"]]
        hit = False
        for t, lab in {(e["text"], e["label"]) for e in r["entities"]}:
            p = _find_bounded(txt, t, 0)
            while p != -1:
                end = p + len(t)
                tot_l[lab] += 1
                if not any(s <= p and end <= e for s, e in spans):
                    miss_l[lab] += 1
                    hit = True
                p = _find_bounded(txt, t, end)
        arts += hit
    m["missed_within_article"] = round(sum(miss_l.values()) / max(1, sum(tot_l.values())), 4)
    m["missed_within_article_by_label"] = {l: round(miss_l[l] / tot_l[l], 4) for l in sorted(tot_l)}
    m["articles_with_within_article_miss"] = arts

    # 1c. tổ chức trong chức danh: tỷ lệ phần tổ chức được gán (guideline G6: phải gán)
    def inner_rate(phrase, org):
        c = k = 0
        for r in recs:
            spans = {(e["start_char"], e["end_char"]) for e in r["entities"]}
            for mt in re.finditer(re.escape(phrase), r["full_text"]):
                c += 1
                st = mt.start() + phrase.index(org)
                k += (st, st + len(org)) in spans
        return f"{k}/{c}"
    m["org_in_title_tagged"] = {"Thủ tướng Chính phủ": inner_rate("Thủ tướng Chính phủ", "Chính phủ"),
                                "Chủ tịch Quốc hội": inner_rate("Chủ tịch Quốc hội", "Quốc hội")}

    # 2. mâu thuẫn nhãn
    multi = {t: dict(c) for t, c in text_labels.items() if len(c) > 1}
    m["multi_label_strings"] = len(multi)
    m["multi_label_top"] = dict(sorted(multi.items(), key=lambda x: -sum(x[1].values()))[:10])
    minority = sum(sum(c.values()) - c.most_common(1)[0][1] for c in text_labels.values())
    m["minority_label_share"] = round(minority / max(1, len(ents)), 4)
    m["same_string_two_labels_in_article"] = sum(
        1 for r in recs for t in {e["text"] for e in r["entities"]}
        if len({e["label"] for e in r["entities"] if e["text"] == t}) > 1)

    # 3. vi phạm guideline
    _, st = apply_guideline_rules([dict(e) for e in ents])
    m["violations"] = {
        "stoplist": st["stoplist"],
        f"span_gt_{MAX_SPAN_WORDS}_words": sum(len(e["text"].split()) > MAX_SPAN_WORDS for e in ents),
        "doc_without_id": st["doc_no_id"],
        "per_lowercase": st["per_lowercase"],
        "forced_label_mismatch": st["forced_relabel"],
        "per_single_initial": sum(e["label"] == "PER" and bool(PER_INITIALS_RE.match(e["text"])) for e in ents),
        "generic_head_standalone": sum(e["text"].lower() in FINAL_STOPLIST for e in ents),
        "span_with_parenthesis": sum("(" in e["text"] for e in ents),
        "invalid_label": sum(e["label"] not in VALID_LABELS for e in ents),
        "overlap": sum(1 for r in recs for a, b in zip(sorted((e["start_char"], e["end_char"]) for e in r["entities"]),
                                                        sorted((e["start_char"], e["end_char"]) for e in r["entities"])[1:])
                       if a[1] > b[0]),
        "entity_count_mismatch": sum(r.get("entity_count", len(r["entities"])) != len(r["entities"]) for r in recs),
        "slice_mismatch": sum(r["full_text"][e["start_char"]:e["end_char"]] != e["text"]
                              for r in recs for e in r["entities"]),
    }

    # 4. mật độ
    dens = defaultdict(list)
    for r in recs:
        d = len(r["entities"]) / max(1, len(r["full_text"].split())) * 100
        dens[standardize_category(r.get("standardized_category") or r.get("category", ""))].append(d)
    all_d = [x for v in dens.values() for x in v]
    m["density_per_100w_median"] = round(statistics.median(all_d), 2) if all_d else None
    m["articles_density_lt_1"] = sum(x < 1 for x in all_d)
    m["density_by_category"] = {c: round(statistics.median(v), 2) for c, v in sorted(dens.items())}
    return m


def f1(a, b):
    tp = len(a & b)
    p = tp / len(b) if b else 0.0
    r = tp / len(a) if a else 0.0
    return round(2 * p * r / (p + r), 4) if p + r else 0.0


def pair_agreement(key_a, key_b):
    sys.path.insert(0, str(Path(__file__).parent))
    from modal_label_v2 import tag_path

    def load_tags(k):
        return {r["article_id"]: r for r in load(tag_path(k))}

    A, B = load_tags(key_a), load_tags(key_b)
    common = sorted(set(A) & set(B))
    sa, sb, spa, spb = set(), set(), set(), set()
    per = defaultdict(lambda: (set(), set()))
    for aid in common:
        for side, rec, S, SP in (("a", A[aid], sa, spa), ("b", B[aid], sb, spb)):
            for e in rec["entities"]:
                k = (aid, e["start_char"], e["end_char"])
                S.add(k + (e["label"],))
                SP.add(k)
                per[e["label"]][0 if side == "a" else 1].add(k)
    chunks = [c for rec in list(A.values()) + list(B.values()) for c in rec["chunks"]]
    return {
        "articles_compared": len(common),
        "f1_exact_span_label": f1(sa, sb),
        "f1_span_only": f1(spa, spb),
        "f1_by_label": {lab: f1(*per[lab]) for lab in VALID_LABELS},
        "mentions": {key_a: len(sa), key_b: len(sb)},
        "chunks_low_copy_fidelity(<0.95)": sum(c["fidelity"] < 0.95 for c in chunks),
        "chunks_truncated": sum(c["finish"] == "length" for c in chunks),
        "tags_unaligned": sum(c["unaligned"] for c in chunks),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*", help="file jsonl dạng ner_gold (có full_text + entities)")
    ap.add_argument("--pair", nargs=2, metavar=("MODEL_A", "MODEL_B"), help="đo đồng thuận 2 model (tags_*.jsonl)")
    ap.add_argument("--only-ids-from", help="chỉ đánh giá các bài có trong file này (để so v0 vs v2 trên cùng tập)")
    ap.add_argument("--out", default=str(V2_DIR / "quality_report.json"))
    args = ap.parse_args()

    only_ids = None
    if args.only_ids_from:
        only_ids = {r["article_id"] for r in load(args.only_ids_from)}

    report = {}
    for fp in args.files:
        report[fp] = intrinsic_metrics(load(fp, only_ids))
    if args.pair:
        report["agreement"] = pair_agreement(*args.pair)

    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.files:
        keys = ["mentions", "missed_rate_frequent", "missed_within_article", "articles_with_within_article_miss",
                "minority_label_share", "same_string_two_labels_in_article", "density_per_100w_median",
                "articles_density_lt_1"]
        print("\n" + "=" * 100)
        print(f"{'chỉ số':38}" + "".join(f"{Path(f).name[:28]:>30}" for f in args.files))
        for k in keys:
            print(f"{k:38}" + "".join(f"{str(report[f][k]):>30}" for f in args.files))
        for k in report[args.files[0]]["missed_within_article_by_label"]:
            print(f"{'sót trong bài: ' + k:38}" + "".join(f"{report[f]['missed_within_article_by_label'].get(k, '-'):>30}" for f in args.files))
        for k in report[args.files[0]]["org_in_title_tagged"]:
            print(f"{'gán tổ chức trong: ' + k[:19]:38}" + "".join(f"{report[f]['org_in_title_tagged'][k]:>30}" for f in args.files))
        for k in report[args.files[0]]["violations"]:
            print(f"{'vi phạm: ' + k:38}" + "".join(f"{report[f]['violations'][k]:>30}" for f in args.files))
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[+] Báo cáo: {args.out}")


if __name__ == "__main__":
    main()
