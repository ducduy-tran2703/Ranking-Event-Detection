"""
================================================================================
NER GOLD v3 = ner_gold_v2 + các luật sửa tự động theo guideline v1.1
================================================================================
Bước 1 (file này): áp R1-R3 của src/audit_gold_v3.py cho cả train/val/test (chỉ dựa trên guideline
và văn bản, không dùng dự đoán của model -> không làm lệch đánh giá):
  R1 bỏ danh từ mô tả trước địa danh   "thủ đô Praha" -> "Praha"
  R3 bỏ tước hiệu khỏi PER            "Vua Charles III" -> "Charles III"
  R2 tách tại dấu phẩy phân cấp (G10)  "Cục X, Bộ Y" -> "Cục X" + "Bộ Y"
  R6 xóa span "Tổ quốc", "Thủ đô" đứng một mình (danh từ chung, guideline v1.1 mục 3)
Span được sửa giữ `src` cũ và thêm "+v3_<luật>" (vd "judge+v3_R2").

Bước 2 (tùy chọn, --oof / --val-preds): bỏ sót R4/R5 của audit_gold_v3 chỉ được thêm khi model
KHÔNG nhìn thấy bài đó cũng dự đoán đúng span + nhãn:
  - train: dự đoán ngoài mẫu của cross-validation (modal_train_ner.py --stage cv)
  - val:   dự đoán của các model train trên train (mọi file --val-preds đều phải đồng ý)
  - test:  KHÔNG áp (không dùng model đang được đánh giá để sửa nhãn test)
Một đề xuất được nhận khi (theo thứ tự):
  +model      model dự đoán đúng span + nhãn
  +guideline  chuỗi có nhãn cố định trong guideline (Quốc khánh, Tết, Chính phủ, Trung ương Đảng, FIFA...)
              và model không dự đoán span nào dài hơn bao trùm nó ("Quốc hội Côte d'Ivoire")
  +model_sub  model dự đoán cùng nhãn nhưng span cụt nằm trong đề xuất ("Tết Đinh Mùi 2027" / model
              "Đinh Mùi 2027"), không có span nào vượt ra ngoài đề xuất, đề xuất >= 4 âm tiết
Span thêm có src = "v3_R4+model", "v3_R5+guideline", ...
Test (--test-review): đề xuất R4/R5 được xét tay theo guideline, KHÔNG xem dự đoán của model; quyết định
(nhận / loại / đổi nhãn / sửa ranh giới, kèm lý do) lưu ở results/audit_v3/test_review_decisions.json.
Span thêm có src = "v3_R4+review".

Cách dùng:
  python src/build_gold_v3.py
  python src/build_gold_v3.py --oof results/bamibert/<cv-run>/train_oof_predictions.jsonl \
      --val-preds results/bamibert/<run>/val_predictions.jsonl results/longformer/<run>/val_predictions.jsonl
  python src/prepare_ner_data.py --gold data/labeling_v3/ner_gold_v3.jsonl
Đầu ra: data/labeling_v3/{ner_gold_v3.jsonl, build_report_v3.json}
================================================================================
"""

import re
import sys
import json
import random
import argparse
from collections import Counter, defaultdict

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from ner_common import ROOT, DATA_DIR, V2_DIR
from audit_gold_v3 import r1_desc_prefix, r2_comma_split, r3_per_title, find_omissions, strong_corpus_strings, \
    load_splits, NEVER_LABEL, FIXED_LABEL

V3_DIR = DATA_DIR / "labeling_v3"
RULES = (("R1", r1_desc_prefix), ("R3", r3_per_title), ("R2", r2_comma_split))


def fix_article(rec, stats):
    text, out = rec["full_text"], []
    for e in sorted(rec["entities"], key=lambda e: e["start_char"]):
        if e["text"] in NEVER_LABEL:
            stats["spans_removed_R6"] += 1
            continue
        cur, applied = [e], []
        for name, fn in RULES:
            nxt = []
            for c in cur:
                res = fn(text, c)
                if res:
                    applied.append(name)
                nxt += res if res else [c]
            cur = nxt
        if applied:
            tag = "+".join(f"v3_{a}" for a in dict.fromkeys(applied))
            src = e.get("src", "?")
            cur = [{**c, "src": f"{src}+{tag}"} for c in cur]
            for a in dict.fromkeys(applied):
                stats[f"spans_fixed_{a}"] += 1
            stats["spans_added_by_split"] += len(cur) - 1
        out += cur

    # kiểm tra: offset khớp văn bản, không rỗng, không chồng lấn
    out.sort(key=lambda e: e["start_char"])
    for e in out:
        assert e["text"] and text[e["start_char"]:e["end_char"]] == e["text"], (rec["article_id"], e)
    for a, b in zip(out, out[1:]):
        assert a["end_char"] <= b["start_char"], (rec["article_id"], a, b)
    return {**rec, "entities": out, "entity_count": len(out)}


def load_preds(path):
    with open(path, encoding="utf-8") as f:
        return {r["article_id"]: {tuple(p) for p in r["pred"]} for r in map(json.loads, f)}


ADMIN_TAIL_RE = re.compile(r"(tỉnh|huyện|xã|thành phố|phường|quận|thị xã)$")
CAPITALIZED_NEXT_RE = re.compile(r"^ [A-ZĐÀ-Ỹ]")


def decide(new, confirm, text):
    """Trả về lý do nhận ("model" / "guideline" / "model_sub") hoặc None nếu loại."""
    s, e, label = new["start_char"], new["end_char"], new["label"]
    if all((s, e, label) in c for c in confirm):
        return "model"
    overlapping = [[p for p in c if p[0] < e and s < p[1]] for c in confirm]
    if any(p[0] < s or p[1] > e for ov in overlapping for p in ov):
        return None
    if FIXED_LABEL.get(new["text"]) == label:
        # "Chính phủ Nauru", "Quốc hội Lào": cơ quan + địa danh đi liền là một span ORG -> không thêm phần cụt
        if label == "ORG" and CAPITALIZED_NEXT_RE.match(text[e:e + 3]):
            return None
        return "guideline"
    # model đoán span cụt: chỉ tin với tên dài (tên sự kiện, chương trình); tên ngắn/chung chung
    # ("Giải thưởng", "ngành Tư pháp", "Bảo hiểm xã hội tỉnh") thì đúng chỉ khoảng một nửa
    if (len(new["text"].split()) >= 4 and not ADMIN_TAIL_RE.search(new["text"])
            and all(any(p[2] == label for p in ov) for ov in overlapping)):
        return "model_sub"
    return None


def add_omissions(out, oof, val_preds, stats, examples):
    """Bước 2: thêm span bỏ sót (R4/R5) khi dự đoán ngoài mẫu xác nhận."""
    split_of = load_splits()
    corpus_strong = strong_corpus_strings(out)
    for r in out:
        split = split_of[r["article_id"]]
        if split == "train":
            confirm = [oof.get(r["article_id"])] if oof else []
        elif split == "val":
            confirm = [vp.get(r["article_id"]) for vp in val_preds]
        else:
            continue
        if not confirm or any(c is None for c in confirm):
            continue
        added = []
        for rule, new in find_omissions(r["full_text"], r["entities"], corpus_strong):
            key = (new["start_char"], new["end_char"], new["label"])
            reason = decide(new, confirm, r["full_text"])
            ok = reason is not None
            stats[f"{split}_{rule}_{'accepted_' + reason if ok else 'rejected'}"] += 1
            t = r["full_text"]
            ex = (f"{split} +{new['label']} {t[max(0, key[0] - 40):key[0]]}[{new['text']}]"
                  f"{t[key[1]:key[1] + 25]}").replace("\n", " ")
            examples[f"accepted_{reason}" if ok else "rejected"].append(ex)
            if ok:
                added.append({**new, "src": f"v3_{rule.split('_')[0]}+{reason}"})
        if added:
            r["entities"] = sorted(r["entities"] + added, key=lambda e: e["start_char"])
            r["entity_count"] = len(r["entities"])


def apply_test_review(out, review_path, stats):
    """Test: đề xuất bỏ sót R4/R5 được một người xét độc lập (không dùng dự đoán của model trên test).
    Khớp đề xuất theo (article_id, start, end, label) trong results/audit_v3/test_candidates.jsonl."""
    review = json.load(open(review_path, encoding="utf-8"))
    cands = {}
    with open(ROOT / review["candidates_file"], encoding="utf-8") as f:
        for c in map(json.loads, f):
            cands[(c["article_id"], c["start_char"], c["end_char"], c["label"])] = review["decisions"][str(c["id"])]
    split_of = load_splits()
    for r in out:
        if split_of[r["article_id"]] != "test":
            continue
        t, added = r["full_text"], []
        for rule, new in find_omissions(t, r["entities"], strong_corpus_strings(out)):
            d = cands.get((r["article_id"], new["start_char"], new["end_char"], new["label"]))
            if d is None:
                stats["test_candidates_without_decision"] += 1
                continue
            stats[f"test_review_{d['action']}"] += 1
            if d["action"] == "reject":
                continue
            if d["action"] == "relabel":
                new = {**new, "label": d["label"]}
            elif d["action"] == "fix_span":
                # lần xuất hiện của span đã sửa chồng lên vị trí đề xuất
                s0, e0 = new["start_char"], new["end_char"]
                hits = [m.start() for m in re.finditer(re.escape(d["text"]), t)
                        if m.start() < e0 and s0 < m.start() + len(d["text"])]
                if not hits:
                    stats["test_review_fix_span_not_found"] += 1
                    continue
                s = hits[0]
                new = {"text": d["text"], "label": d["label"], "start_char": s, "end_char": s + len(d["text"])}
            over = [e for e in r["entities"] + added
                    if e["start_char"] < new["end_char"] and new["start_char"] < e["end_char"]]
            if over:
                # sửa ranh giới: span gold cũ nằm gọn trong span mới ("Đại học Quốc gia" -> "Đại học Quốc gia
                # Hà Nội") thì thay thế; chồng lấn kiểu khác thì bỏ qua
                inside = all(new["start_char"] <= e["start_char"] and e["end_char"] <= new["end_char"] for e in over)
                if d["action"] != "fix_span" or not inside:
                    stats["test_review_skipped_overlap"] += 1
                    continue
                r["entities"] = [e for e in r["entities"] if e not in over]
                added = [e for e in added if e not in over]
                stats["test_review_fix_span_replaced_gold"] += len(over)
            added.append({**new, "src": f"v3_{rule.split('_')[0]}+review"})
        if added:
            r["entities"] = sorted(r["entities"] + added, key=lambda e: e["start_char"])
            r["entity_count"] = len(r["entities"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--oof", help="dự đoán ngoài mẫu trên train (cross-validation)")
    ap.add_argument("--val-preds", nargs="*", default=[], help="dự đoán trên val của các model train trên train")
    ap.add_argument("--test-review", help="quyết định xét tay cho đề xuất bỏ sót trên test "
                                          "(results/audit_v3/test_review_decisions.json)")
    args = ap.parse_args()

    stats = Counter()
    recs = [json.loads(l) for l in open(V2_DIR / "ner_gold_v2.jsonl", encoding="utf-8")]
    V3_DIR.mkdir(parents=True, exist_ok=True)
    before = Counter(e["label"] for r in recs for e in r["entities"])
    out = [fix_article(r, stats) for r in recs]
    examples = defaultdict(list)
    if args.oof or args.val_preds:
        add_omissions(out, load_preds(args.oof) if args.oof else None,
                      [load_preds(p) for p in args.val_preds], stats, examples)
    if args.test_review:
        apply_test_review(out, args.test_review, stats)
    if args.oof or args.val_preds or args.test_review:
        for r in out:  # kiểm tra lại sau khi thêm
            for a, b in zip(r["entities"], r["entities"][1:]):
                assert a["end_char"] <= b["start_char"], (r["article_id"], a, b)
    after = Counter(e["label"] for r in out for e in r["entities"])
    with open(V3_DIR / "ner_gold_v3.jsonl", "w", encoding="utf-8") as f:
        for r in out:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    report = {
        "input": "data/labeling_v2/ner_gold_v2.jsonl",
        "guideline": "docs/NER_GUIDELINE.md v1.1",
        "step": "1 - R1/R2/R3 (luật, cả 3 tập)" + (" + 2 - R4/R5 xác nhận bằng dự đoán ngoài mẫu (train/val)"
                                                  if examples else ""),
        "step2_inputs": {"oof": args.oof, "val_preds": args.val_preds, "test_review": args.test_review},
        "stats": dict(stats),
        "entities_before": sum(before.values()), "entities_after": sum(after.values()),
        "labels_before": dict(before.most_common()), "labels_after": dict(after.most_common()),
    }
    random.seed(0)
    report["step2_examples"] = {k: random.sample(v, min(30, len(v))) for k, v in examples.items()}
    (V3_DIR / "build_report_v3.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
