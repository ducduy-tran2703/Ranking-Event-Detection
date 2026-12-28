"""
================================================================================
SO DỰ ĐOÁN TẦNG SILVER VỚI GOLD V3 (chạy local, không cần GPU)
================================================================================
Đầu vào: results/<model>/<run>/silver_predictions.jsonl
         (tạo bởi: modal run src/modal_train_ner.py --stage predict)
         + data/labeling_v3/ner_gold_v3.jsonl + data/ner_splits/{train,val,test}.jsonl (để biết bài thuộc tập nào)

Báo cáo:
  1. F1 trên 4.000 bài có gold, TÁCH theo tập:
       train (3.200) — model đã học trên chính nhãn này -> số lạc quan, chỉ để tham khảo;
       val   (400)   — dùng chọn epoch -> hơi lạc quan;
       test  (400)   — chưa từng dùng -> con số đáng tin.
     Thêm F1 theo chuyên mục / nguồn báo trên val+test.
  2. Kiểm tra pipeline: dự đoán silver của 400 bài test so với test_predictions.jsonl của stage test
     (cùng checkpoint, cùng cách mã hóa -> phải gần như trùng khớp).
  3. Thống kê toàn bộ silver: số thực thể theo nhãn / nguồn / chuyên mục, mật độ thực thể theo độ dài bài
     (bài dài hơn dữ liệu train > 1.000 từ, bài nhiều cửa sổ) -> dấu hiệu lệch phân phối.
  4. Ghi bộ thực thể silver đầy đủ (kèm text, metadata) -> data/silver_ner/entities_<model>_<run>.jsonl.
     Offset tính trên full_text = ner_common.build_full_text(bài silver).

Cách dùng:
  python src/compare_silver_gold.py [--run 20260929-1451-seed43] [--model bamibert]
Đầu ra: in màn hình + results/<model>/<run>/silver_vs_gold.json + data/silver_ner/...
================================================================================
"""

import sys
import json
import argparse
from collections import Counter, defaultdict

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from ner_common import ROOT, DATA_DIR, build_full_text, standardize_category
from modal_train_ner import span_metrics, LABELS, FINAL_RUN

GOLD_FILE = DATA_DIR / "labeling_v3" / "ner_gold_v3.jsonl"
SPLITS_DIR = DATA_DIR / "ner_splits"
SILVER_DIR = DATA_DIR / "silver"
OUT_DIR = DATA_DIR / "silver_ner"
LENGTH_BINS = [(0, 150), (150, 400), (400, 1000), (1000, 1600), (1600, 10**9)]  # số từ nội dung; train: 400-1.000


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)


def split_ids():
    return {r["article_id"]: s for s in ("train", "val", "test") for r in read_jsonl(SPLITS_DIR / f"{s}.jsonl")}


def length_bin(n):
    for lo, hi in LENGTH_BINS:
        if lo <= n < hi:
            return f"{lo}-{hi if hi < 10**9 else ''}"


def short(m):
    return {"P": m["micro"]["precision"], "R": m["micro"]["recall"], "F1": m["micro"]["f1"],
            "macro_F1": m["macro_f1"], "n_gold": m["micro"]["support"]}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="bamibert")
    ap.add_argument("--run", default=FINAL_RUN)
    args = ap.parse_args()
    run_dir = ROOT / "results" / args.model / args.run
    preds = {r["article_id"]: r for r in read_jsonl(run_dir / "silver_predictions.jsonl")}
    report = {"model": args.model, "run": args.run, "silver_articles": len(preds)}

    # ---- 1. so với gold theo tập ----
    sid = split_ids()
    gold = {g["article_id"]: g for g in read_jsonl(GOLD_FILE)}
    missing = [a for a in gold if a not in preds]
    if missing:
        raise SystemExit(f"{len(missing)} bài gold không có dự đoán silver (vd {missing[0]})")
    by_split, by_cat, by_src = defaultdict(lambda: ([], [])), defaultdict(lambda: ([], [])), defaultdict(lambda: ([], []))
    for aid, g in gold.items():
        p = [tuple(x) for x in preds[aid]["pred"]]
        gs = [(e["start_char"], e["end_char"], e["label"]) for e in g["entities"]]
        s = sid[aid]
        for key, d in ((s, by_split), ("all_4000", by_split)):
            d[key][0].append(p), d[key][1].append(gs)
        if s != "train":
            by_cat[g["standardized_category"]][0].append(p), by_cat[g["standardized_category"]][1].append(gs)
            by_src[g["source"]][0].append(p), by_src[g["source"]][1].append(gs)
    report["vs_gold"] = {k: span_metrics(*by_split[k]) for k in ("test", "val", "train", "all_4000")}
    report["vs_gold_val_test_by_category"] = {k: short(span_metrics(*v)) for k, v in sorted(by_cat.items())}
    report["vs_gold_val_test_by_source"] = {k: short(span_metrics(*v)) for k, v in sorted(by_src.items())}

    print(f"== So với gold v3 ({args.model}/{args.run})")
    print(f"   {'tập':9s} {'bài':>5s} {'P':>7s} {'R':>7s} {'F1':>7s} {'macro':>7s}")
    for k in ("test", "val", "train", "all_4000"):
        m = report["vs_gold"][k]
        print(f"   {k:9s} {len(by_split[k][0]):5d} {m['micro']['precision']:7.4f} {m['micro']['recall']:7.4f} "
              f"{m['micro']['f1']:7.4f} {m['macro_f1']:7.4f}")
    print("   (train đã được học -> lạc quan; val dùng chọn epoch; test là con số đáng tin)")
    print("   F1 từng nhãn trên test: " + " · ".join(
        f"{l} {report['vs_gold']['test']['per_label'][l]['f1']:.3f}" for l in LABELS))
    print("   F1 theo chuyên mục (val+test): " + " · ".join(
        f"{k} {v['F1']:.3f}" for k, v in report["vs_gold_val_test_by_category"].items()))
    print("   F1 theo nguồn (val+test): " + " · ".join(
        f"{k} {v['F1']:.3f}" for k, v in report["vs_gold_val_test_by_source"].items()))

    # ---- 2. kiểm tra pipeline với stage test ----
    tp_file = run_dir / "test_predictions.jsonl"
    if tp_file.exists():
        same = diff_spans = 0
        n = 0
        for r in read_jsonl(tp_file):
            a, b = set(map(tuple, r["pred"])), set(map(tuple, preds[r["article_id"]]["pred"]))
            n += 1
            same += a == b
            diff_spans += len(a ^ b)
        report["pipeline_check_vs_test_stage"] = {"articles": n, "identical": same, "differing_spans": diff_spans}
        print(f"\n== Kiểm tra pipeline: {same}/{n} bài test cho dự đoán trùng khớp với stage test "
              f"({diff_spans} span khác nhau)")

    # ---- 3 + 4. thống kê toàn silver + ghi bộ thực thể ----
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_file = OUT_DIR / f"entities_{args.model}_{args.run}.jsonl"
    lab, lab_src, lab_cat = Counter(), defaultdict(Counter), defaultdict(Counter)
    dens = defaultdict(lambda: [0, 0, 0])  # bin -> [bài, thực thể, số từ]
    multi = [0, 0, 0]
    n_art = n_ent = 0
    with open(out_file, "w", encoding="utf-8") as fo:
        for p in sorted(SILVER_DIR.glob("*.jsonl")):
            for a in read_jsonl(p):
                text = build_full_text(a)
                pr = preds[a["article_id"]]
                cat = standardize_category(a.get("category"))
                ents = [{"text": text[s:e], "label": l, "start_char": s, "end_char": e} for s, e, l in pr["pred"]]
                words = len((a.get("content_text") or "").split())
                for e in ents:
                    lab[e["label"]] += 1
                    lab_src[a["source"]][e["label"]] += 1
                    lab_cat[cat][e["label"]] += 1
                d = dens[length_bin(words)]
                d[0] += 1; d[1] += len(ents); d[2] += len(text.split())
                if pr["windows"] > 1:
                    multi[0] += 1; multi[1] += len(ents); multi[2] += len(text.split())
                n_art += 1
                n_ent += len(ents)
                fo.write(json.dumps({
                    "article_id": a["article_id"], "source": a["source"], "category": a.get("category"),
                    "standardized_category": cat, "published_at": a.get("published_at"), "url": a.get("url"),
                    "title": a.get("title"), "in_gold": a["article_id"] in gold,
                    "gold_split": sid.get(a["article_id"]), "windows": pr["windows"],
                    "entity_count": len(ents), "entities": ents}, ensure_ascii=False) + "\n")

    per100 = lambda d: round(100 * d[1] / d[2], 2) if d[2] else 0.0
    report["silver"] = {
        "articles": n_art, "entities": n_ent, "entities_per_article": round(n_ent / n_art, 1),
        "by_label": dict(lab.most_common()),
        "by_source": {k: dict(v.most_common()) for k, v in sorted(lab_src.items())},
        "by_category": {k: dict(v.most_common()) for k, v in sorted(lab_cat.items())},
        "density_by_content_words": {k: {"articles": d[0], "entities": d[1], "per_100_words": per100(d)}
                                     for k, d in dens.items()},
        "multi_window_articles": {"articles": multi[0], "entities": multi[1], "per_100_words": per100(multi)},
        "output_file": str(out_file.relative_to(ROOT)),
    }
    s = report["silver"]
    print(f"\n== Toàn bộ silver: {n_art} bài, {n_ent} thực thể ({s['entities_per_article']}/bài)")
    print("   theo nhãn: " + " · ".join(f"{k} {v}" for k, v in s["by_label"].items()))
    print("   mật độ theo số từ nội dung (thực thể/100 từ; gold train 400-1.000 từ):")
    for lo, hi in LENGTH_BINS:
        k = length_bin(lo)
        if k in s["density_by_content_words"]:
            d = s["density_by_content_words"][k]
            print(f"     {k:>10s}: {d['articles']:6d} bài, {d['entities']:7d} thực thể, {d['per_100_words']:.2f}/100 từ")
    mw = s["multi_window_articles"]
    print(f"   bài > 2.048 token (nhiều cửa sổ): {mw['articles']} bài, {mw['per_100_words']:.2f}/100 từ")

    out = run_dir / "silver_vs_gold.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[+] {out}\n[+] {out_file}")


if __name__ == "__main__":
    main()
