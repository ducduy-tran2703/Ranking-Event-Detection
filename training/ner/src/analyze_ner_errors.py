"""
================================================================================
PHÂN TÍCH LỖI NER TRÊN VAL (chạy local, không cần GPU)
================================================================================
Đầu vào: data/ner_splits/<split>.jsonl + results/<model>/<run>/<split>_predictions.jsonl
         (tạo bởi: modal run src/modal_train_ner.py --stage test --run <run> --split val)

Mỗi span gold / dự đoán được xếp vào đúng một loại:
  correct      khớp tuyệt đối (start, end, label)
  wrong_label  cùng ranh giới, khác nhãn
  boundary     chồng lấn, cùng nhãn, lệch ranh giới
  both         chồng lấn, lệch cả ranh giới lẫn nhãn
  missed       gold không chồng lấn dự đoán nào
  spurious     dự đoán không chồng lấn gold nào

Thêm:
  - tỷ lệ lỗi theo nguồn gốc nhãn gold (`src` trong ner_gold_v2: agree / judge / propagated ...):
    lỗi dồn vào nhãn do trọng tài quyết định -> nhiều khả năng là nhiễu nhãn, không phải lỗi model;
  - lỗi chung của 2 model (cả hai cùng sai một span gold) -> ứng viên nhãn gold sai.

Cách dùng:
  python src/analyze_ner_errors.py --run 20260928-2200 [--split val] [--examples 12]
Đầu ra: in ra màn hình + results/error_analysis_<run>_<split>.json
================================================================================
"""

import sys
import json
import argparse
from collections import Counter, defaultdict

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from ner_common import ROOT, V2_DIR, VALID_LABELS
from prepare_ner_data import OUT_DIR

MODELS = ("bamibert", "longformer")
RESULTS_DIR = ROOT / "results"


def load_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f]


def classify(gold, pred):
    """Trả về (loại lỗi của từng span gold, loại lỗi của từng span dự đoán)."""
    gold_kind, pred_kind = {}, {}
    pset = set(pred)
    for g in gold:
        if g in pset:
            gold_kind[g] = "correct"
            continue
        over = [p for p in pred if p[0] < g[1] and g[0] < p[1]]
        if not over:
            gold_kind[g] = "missed"
        elif any(p[0] == g[0] and p[1] == g[1] for p in over):
            gold_kind[g] = "wrong_label"
        elif any(p[2] == g[2] for p in over):
            gold_kind[g] = "boundary"
        else:
            gold_kind[g] = "both"
    gset = set(gold)
    for p in pred:
        if p in gset:
            pred_kind[p] = "correct"
        elif not any(g[0] < p[1] and p[0] < g[1] for g in gold):
            pred_kind[p] = "spurious"
        else:
            pred_kind[p] = "overlap"  # đã tính ở phía gold
    return gold_kind, pred_kind


def ctx(text, s, e, r=35):
    return (text[max(0, s - r):s] + "[" + text[s:e] + "]" + text[e:e + r]).replace("\n", " ")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", required=True)
    ap.add_argument("--split", default="val")
    ap.add_argument("--examples", type=int, default=12)
    args = ap.parse_args()

    arts = {a["article_id"]: a for a in load_jsonl(OUT_DIR / f"{args.split}.jsonl")}
    src_of = {}
    for r in load_jsonl(V2_DIR / "ner_gold_v2.jsonl"):
        if r["article_id"] in arts:
            for e in r["entities"]:
                src_of[(r["article_id"], e["start_char"], e["end_char"], e["label"])] = e.get("src", "?")

    preds = {}
    for m in MODELS:
        path = RESULTS_DIR / m / args.run / f"{args.split}_predictions.jsonl"
        preds[m] = {r["article_id"]: [tuple(x) for x in r["pred"]] for r in load_jsonl(path)}

    report = {"run": args.run, "split": args.split, "models": {}}
    gold_wrong_by = {m: set() for m in MODELS}
    for m in MODELS:
        kinds, by_label, by_src = Counter(), defaultdict(Counter), defaultdict(Counter)
        confusion = Counter()
        missed_txt, spurious_txt, boundary_ex, label_ex = Counter(), Counter(), [], []
        for aid, a in arts.items():
            text = a["full_text"]
            gold = [(e["start_char"], e["end_char"], e["label"]) for e in a["entities"]]
            pred = preds[m].get(aid, [])
            gk, pk = classify(gold, pred)
            for g, k in gk.items():
                kinds[k] += 1
                by_label[g[2]][k] += 1
                by_src[src_of.get((aid, *g), "?")][k] += 1
                if k != "correct":
                    gold_wrong_by[m].add((aid, *g))
                if k == "missed":
                    missed_txt[(text[g[0]:g[1]], g[2])] += 1
                elif k in ("wrong_label", "both"):
                    for p in pred:
                        if p[0] < g[1] and g[0] < p[1]:
                            confusion[(g[2], p[2])] += 1
                            if len(label_ex) < 400:
                                label_ex.append(f"gold {g[2]} -> {p[2]}: {ctx(text, g[0], g[1])}  (dự đoán: {text[p[0]:p[1]]!r})")
                            break
                elif k == "boundary" and len(boundary_ex) < 400:
                    p = next(p for p in pred if p[0] < g[1] and g[0] < p[1] and p[2] == g[2])
                    boundary_ex.append(f"{g[2]} gold {text[g[0]:g[1]]!r} / dự đoán {text[p[0]:p[1]]!r}: {ctx(text, g[0], g[1])}")
            for p, k in pk.items():
                if k == "spurious":
                    kinds["spurious"] += 1
                    by_label[p[2]]["spurious"] += 1
                    spurious_txt[(text[p[0]:p[1]], p[2])] += 1

        n_gold = sum(v for k, v in kinds.items() if k != "spurious")
        rep = {
            "gold_entities": n_gold,
            "kinds": dict(kinds.most_common()),
            "per_label": {l: dict(by_label[l]) for l in VALID_LABELS},
            "error_rate_by_gold_src": {s: {"n": sum(c.values()), "error_rate": round(1 - c["correct"] / sum(c.values()), 4)}
                                       for s, c in sorted(by_src.items(), key=lambda x: -sum(x[1].values()))},
            "confusion_gold_to_pred": [f"{a}->{b}: {n}" for (a, b), n in confusion.most_common(15)],
            "top_missed": [f"{t} ({l}) x{n}" for (t, l), n in missed_txt.most_common(25)],
            "top_spurious": [f"{t} ({l}) x{n}" for (t, l), n in spurious_txt.most_common(25)],
            "label_examples": label_ex[:args.examples * 2],
            "boundary_examples": boundary_ex[:args.examples],
        }
        report["models"][m] = rep

        print(f"\n{'=' * 80}\n{m} / {args.split}: {n_gold} span gold")
        for k in ("correct", "wrong_label", "boundary", "both", "missed", "spurious"):
            print(f"  {k:12s} {kinds[k]:6d}" + (f"  ({kinds[k] / n_gold:.1%} số gold)" if k != "spurious" else ""))
        print("  Tỷ lệ sai theo nguồn gốc nhãn gold:")
        for s, v in rep["error_rate_by_gold_src"].items():
            print(f"    {s:22s} n={v['n']:6d}  sai {v['error_rate']:.1%}")
        print("  Nhầm nhãn (gold -> dự đoán):", ", ".join(rep["confusion_gold_to_pred"][:10]))
        print("  Bỏ sót nhiều nhất:", "; ".join(rep["top_missed"][:15]))
        print("  Gán thừa nhiều nhất:", "; ".join(rep["top_spurious"][:15]))
        print("  Ví dụ sai nhãn:")
        for ex in label_ex[:args.examples]:
            print("    ", ex)
        print("  Ví dụ lệch ranh giới:")
        for ex in boundary_ex[:args.examples]:
            print("    ", ex)

    both_wrong = gold_wrong_by[MODELS[0]] & gold_wrong_by[MODELS[1]]
    only = {m: len(gold_wrong_by[m] - both_wrong) for m in MODELS}
    src_both = Counter(src_of.get(k, "?") for k in both_wrong)
    report["shared_errors"] = {"both_models_wrong": len(both_wrong), "only": only, "by_src": dict(src_both.most_common())}
    print(f"\n{'=' * 80}\nSpan gold cả 2 model cùng sai: {len(both_wrong)} | chỉ một model sai: {only}")
    print("  Nguồn gốc nhãn của các span cả 2 cùng sai:", dict(src_both.most_common()))
    shared_ex = []
    for (aid, s, e, l) in sorted(both_wrong)[:: max(1, len(both_wrong) // args.examples)][:args.examples]:
        text = arts[aid]["full_text"]
        ps = {m: [f"{text[p[0]:p[1]]}/{p[2]}" for p in preds[m][aid] if p[0] < e and s < p[1]] for m in MODELS}
        shared_ex.append(f"gold {l} ({src_of.get((aid, s, e, l), '?')}): {ctx(text, s, e)} | dự đoán {ps}")
    report["shared_error_examples"] = shared_ex
    for ex in shared_ex:
        print("    ", ex)

    out = RESULTS_DIR / f"error_analysis_{args.run}_{args.split}.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nGhi {out}")


if __name__ == "__main__":
    main()
