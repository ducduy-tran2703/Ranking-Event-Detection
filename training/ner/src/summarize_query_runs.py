"""
Tổng hợp thí nghiệm Query NER (results/query_v2/summary_<tag>*.json) qua các seed.

- F1 câu hỏi = micro-F1 trên 363 câu test (data/query_splits_v2), F1 bài báo = micro-F1 trên 400 bài test
  (data/ner_splits), F1 tổng = trung bình hai giá trị (cùng cách chọn epoch trên val), kèm F1 gộp mọi thực thể.
- Mỗi hướng: mean ± std (độ lệch chuẩn mẫu) qua các seed + từng seed.
- Checkpoint tốt nhất của mỗi hướng chọn theo điểm VAL (best_val_micro_f1 = trung bình F1 val câu hỏi + val bài báo),
  KHÔNG theo test.

Cách dùng: python src/summarize_query_runs.py [--tag 20261122]
"""
import argparse
import glob
import json
import statistics
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QDIR = ROOT / "results" / "query_v2"
ROLE = {"baseline": "Baseline", "huong1_finetune": "Hướng 1 – fine-tune", "huong2_gop": "Hướng 2 – train gộp"}


def pooled(row):
    tp = fp = fn = 0
    for s in ("query_test", "article_test"):
        m = row[s]["all"]["micro"]
        t = round(m["recall"] * m["support"])
        p = round(t / m["precision"]) if m["precision"] else 0
        tp, fp, fn = tp + t, fp + p - t, fn + m["support"] - t
    P, R = tp / (tp + fp), tp / (tp + fn)
    return 2 * P * R / (P + R)


def fmt(xs):
    if len(xs) == 1:
        return f"{xs[0]:.4f}"
    return f"{statistics.mean(xs):.4f} ± {statistics.stdev(xs):.4f}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="20261122")
    args = ap.parse_args()
    rows = []
    for f in sorted(glob.glob(str(QDIR / f"summary_{args.tag}*.json"))):
        rows += json.load(open(f, encoding="utf-8"))
    seen, uniq = set(), []
    for r in rows:
        if (r["model"], r["run"]) not in seen:
            seen.add((r["model"], r["run"]))
            uniq.append(r)
    groups = defaultdict(list)
    for r in uniq:
        tm = QDIR / r["model"] / r["run"] / "train_metrics.json"
        r["val_score"] = json.load(open(tm, encoding="utf-8")).get("best_val_micro_f1") if tm.exists() else None
        r["seed"] = r.get("seed") or int(r["run"].rsplit("seed", 1)[-1])
        r["q"] = r["query_test"]["all"]["micro"]["f1"]
        r["a"] = r["article_test"]["all"]["micro"]["f1"]
        r["avg"] = (r["q"] + r["a"]) / 2
        r["pool"] = pooled(r)
        for st in ("standard", "all_lowercase", "messy"):
            r[st] = r["query_test"][st]["micro"]["f1"]
        groups[(r["model"], r["role"])].append(r)

    out = [f"# So sánh Query NER (tag {args.tag})", "",
           "Test: 363 câu hỏi ngắn (523 thực thể) + 400 bài báo (14.414 thực thể). Micro-F1. "
           "F1 tổng = trung bình F1 câu hỏi và F1 bài báo; F1 gộp = gộp mọi thực thể của hai tập (gần như chỉ phản ánh bài báo). "
           "Mean ± std qua các seed; baseline chỉ có 1 checkpoint.", "",
           "| Model | Phương án | Số seed | F1 câu hỏi | F1 bài báo | **F1 tổng** | F1 gộp | Viết hoa | Viết thường | Lộn xộn |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    order = [(m, ro) for m in ("bamibert", "longformer") for ro in ("baseline", "huong1_finetune", "huong2_gop")]
    for k in order:
        g = groups.get(k)
        if not g:
            continue
        c = lambda key: fmt([x[key] for x in g])  # noqa: E731
        out.append(f"| {k[0]} | {ROLE[k[1]]} | {len(g)} | {c('q')} | {c('a')} | **{c('avg')}** | {c('pool')} | "
                   f"{c('standard')} | {c('all_lowercase')} | {c('messy')} |")
    out += ["", "## Từng seed", "", "| Model | Phương án | Run | Val (chọn) | F1 câu hỏi | F1 bài báo | F1 tổng |",
            "|---|---|---|---|---|---|---|"]
    for k in order:
        for x in sorted(groups.get(k, []), key=lambda x: x["seed"]):
            v = f"{x['val_score']:.4f}" if x["val_score"] is not None else "-"
            out.append(f"| {k[0]} | {ROLE[k[1]]} | `{x['run']}` | {v} | {x['q']:.4f} | {x['a']:.4f} | {x['avg']:.4f} |")
    out += ["", "## Checkpoint tốt nhất mỗi hướng (chọn theo val, không theo test)", ""]
    for k in order:
        g = [x for x in groups.get(k, []) if x["val_score"] is not None and k[1] != "baseline"]
        if g:
            b = max(g, key=lambda x: x["val_score"])
            out.append(f"- {k[0]} {ROLE[k[1]]}: `ner-runs:/{k[0]}/{b['run']}/best` (val {b['val_score']:.4f}; "
                       f"test câu hỏi {b['q']:.4f}, bài báo {b['a']:.4f}, tổng {b['avg']:.4f})")
    md = "\n".join(out) + "\n"
    (QDIR / f"final_comparison_{args.tag}.md").write_text(md, encoding="utf-8")
    print(md)


if __name__ == "__main__":
    main()
