"""
================================================================================
LÀM SẠCH NHẸ THỰC THỂ DỰ ĐOÁN TẦNG SILVER (chạy local, không cần GPU)
================================================================================
Đầu vào: data/silver_ner/entities_<model>_<run>.jsonl (tạo bởi src/compare_silver_gold.py)
Đầu ra:  data/silver_ner/entities_<model>_<run>_clean.jsonl — cùng định dạng, thêm:
           - entity bị sửa có trường "rule" (tên luật), "orig_text" nếu bị bóc chức danh, "orig_label" nếu đổi nhãn;
           - mỗi bài có "dropped": các entity bị bỏ kèm "rule" -> xem lại / hoàn tác được.
         results/<model>/<run>/silver_clean_report.json

Chỉ sửa LỖI RÕ theo docs/NER_GUIDELINE.md, thấy khi phân tích silver (phân tích 29/9/2026); không
chuẩn hóa tên (Trump ~ Donald Trump) — việc đó thuộc bước gom cụm sự kiện.

  C1 per_fragment      PER bắt đầu bằng chữ thường (mảnh chức danh: "Đại [sứ]", "Tổng [thống] Putin",
                       "Hoàng [hậu]") -> bóc phần chữ thường nếu còn tên viết hoa ("thống Trump" -> "Trump"),
                       không thì bỏ; trừ tiểu từ trong tên nước ngoài ("bin Laden", "van Dijk").
  C2 per_initial       PER chỉ một chữ cái ("T.", "H") -> bỏ (guideline PER).
  C3 per_title         PER chỉ là chức danh ("Tổng thống") -> bỏ; PER bắt đầu bằng chức danh/tước hiệu
                       ("Tổng thống Trump", "Nữ hoàng Elizabeth") -> bóc, giữ phần tên (G6).
  C4 generic_alone     tên chung đứng một mình trong danh sách "không gán" của guideline ("Bộ", "Sở", "Công an",
                       "UBND", "Đảng", "tỉnh"...) -> bỏ; chuỗi nào gold v3 vẫn gán >= 3 lần thì giữ (quy ước gold);
                       không áp cho PER (tên người "Trường", "Bộ"), ORG "VND" (mã cổ phiếu), EVENT "EURO" (giải đấu),
                       "Sapo"/"SAPO" không đứng trước ":" (công ty, cơ quan; nhãn mẫu G7 chỉ là "Sapo:").
                       KHÔNG bỏ "Ủy ban", "Ban Chỉ đạo", "Thành ủy"...: gold có gán khi chúng chỉ đích danh
                       cơ quan đã nêu trong bài.
  C5 doc_fragment      DOC một từ, không chữ số, không phải từ viết tắt ("Điều", "Quy") -> bỏ;
                       giữ "UNCLOS", "EVFTA", "CPTPP".
  C6 forced_label      bảng phân xử mục 7 (YouTube/TikTok/X -> PRODUCT, Nhà Trắng -> ORG, "Giải thưởng ..." -> EVENT).

Kiểm tra (in ra + ghi báo cáo): số entity gold v3 bị luật đụng tới (phải ~0) và F1 trước/sau trên val/test.

Cách dùng:
  python src/clean_silver_ner.py [--run 20260929-1451-seed43] [--examples 8]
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

from ner_common import (ROOT, DATA_DIR, STOPLIST, FINAL_STOPLIST, FINAL_FORCED_LABELS, PER_INITIALS_RE,
                        _forced_label)
from clean_dataset import PURE_TITLES
from modal_train_ner import span_metrics, FINAL_RUN

SILVER_NER_DIR = DATA_DIR / "silver_ner"
GOLD_FILE = DATA_DIR / "labeling_v3" / "ner_gold_v3.jsonl"
SPLITS_DIR = DATA_DIR / "ner_splits"

# tiểu từ viết thường hợp lệ trong tên nước ngoài
NAME_PARTICLES = {"bin", "ibn", "bint", "al", "el", "de", "del", "della", "di", "da", "das", "dos", "du", "van",
                  "von", "der", "den", "le", "la", "ter", "zu", "y", "mac"}
# chức danh / tước hiệu đứng đầu PER cần bóc (chỉ bóc khi phần còn lại viết hoa)
TITLE_PREFIX_RE = re.compile(
    r"^(Phó Tổng thống|Tổng thống|Thủ tướng|Tổng Bí thư|Chủ tịch nước|Chủ tịch|Ngoại trưởng|Bộ trưởng|"
    r"Nữ hoàng|Quốc vương|Hoàng hậu|Hoàng tử|Hoàng thân|Thái tử|Công chúa|Giáo hoàng|Vua|Phó vương)\s+(?=\S)")
TITLE_ONLY = PURE_TITLES | {"tổng", "tổng thống", "phó tổng thống", "ngoại trưởng", "nữ hoàng", "quốc vương",
                            "hoàng hậu", "hoàng tử", "thái tử", "công chúa", "giáo hoàng", "vua"}
# tên chung đứng một mình: danh sách "không gán" của guideline; chuỗi nào gold v3 có gán >= GOLD_MIN lần
# thì coi là quy ước của gold, không bỏ (loại ra ở main -> generic_alone_set)
GENERIC_ALONE = STOPLIST | FINAL_STOPLIST | {"thường trực", "bệnh", "bệnh viện", "ủy ban nhân dân"}
# tên tiền tệ nhưng là thực thể khác: ORG "VND" (mã cổ phiếu VNDirect), EVENT "EURO" (giải bóng đá)
CURRENCY_OK = {"vnd", "usd", "euro"}
TEMPLATE_LABELS = {"tiêu đề", "sapo", "nội dung"}
GOLD_MIN = 3
generic_alone_set = set(GENERIC_ALONE)


def clean_entity(e, text):
    """Trả về (entity mới hoặc None nếu bỏ, tên luật hoặc None nếu giữ nguyên)."""
    t, lab, low = e["text"], e["label"], e["text"].lower()
    if lab == "PER":
        first = t.split()[0]
        if first[:1].islower() and first.lower() not in NAME_PARTICLES:
            # "thống Trump" -> "Trump"; không còn phần viết hoa ("thống", "công tố") -> bỏ
            m = next((m for m in re.finditer(r"\s(\S)", t) if m.group(1).isupper()), None)
            if m:
                s = e["start_char"] + m.start(1)
                return {**e, "text": text[s:e["end_char"]], "start_char": s, "orig_text": t}, "C1_per_fragment"
            return None, "C1_per_fragment"
        if PER_INITIALS_RE.match(t):
            return None, "C2_per_initial"
        if low in TITLE_ONLY:
            return None, "C3_per_title"
        m = TITLE_PREFIX_RE.match(t)
        if m and t[m.end():][:1].isupper():
            s = e["start_char"] + m.end()
            return {**e, "text": text[s:e["end_char"]], "start_char": s, "orig_text": t}, "C3_per_title"
    # PER không xét ở đây: "ông Trường", "rủ Bộ, Thái, Chiến" là tên người; chức danh PER đã qua C3.
    # Nhãn mẫu (G7) chỉ bỏ khi đúng là tiêu đề mục "Sapo:"; "Sapo" (công ty), "SAPO" (cơ quan Ukraine) giữ.
    template_ok = low in TEMPLATE_LABELS and text[e["end_char"]:e["end_char"] + 1] != ":"
    if (low in generic_alone_set and lab != "PER" and not template_ok
            and not (lab in ("ORG", "EVENT") and low in CURRENCY_OK)):
        return None, "C4_generic_alone"
    if lab == "DOC" and " " not in t and not re.search(r"\d", t) and not t.isupper():
        return None, "C5_doc_fragment"
    forced = FINAL_FORCED_LABELS.get(t) or _forced_label(t)
    if forced and forced != lab:
        return {**e, "label": forced, "orig_label": lab}, "C6_forced_label"
    return e, None


def clean_article(ents, text):
    kept, dropped, rules = [], [], Counter()
    for e in ents:
        new, rule = clean_entity(e, text)
        if rule:
            rules[rule] += 1
        if new is None:
            dropped.append({**e, "rule": rule})
        else:
            kept.append({**new, "rule": rule} if rule else new)
    return kept, dropped, rules


def as_spans(ents):
    return [(e["start_char"], e["end_char"], e["label"]) for e in ents]


def read_jsonl(path):
    with open(path, encoding="utf-8") as f:
        for line in f:
            yield json.loads(line)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="bamibert")
    ap.add_argument("--run", default=FINAL_RUN)
    ap.add_argument("--examples", type=int, default=8)
    args = ap.parse_args()
    run_dir = ROOT / "results" / args.model / args.run
    report = {"model": args.model, "run": args.run}

    # ---- 0. tên chung mà gold v3 vẫn gán (quy ước của gold) -> không bỏ ----
    gold_low = Counter(e["text"].lower() for g in read_jsonl(GOLD_FILE) for e in g["entities"])
    kept_generic = {s: gold_low[s] for s in GENERIC_ALONE if gold_low[s] >= GOLD_MIN}
    generic_alone_set.difference_update(kept_generic)
    report["generic_kept_because_gold_labels_them"] = kept_generic
    print(f"== Tên chung gold v3 vẫn gán >= {GOLD_MIN} lần -> không bỏ: {kept_generic}")

    # ---- 1. luật đụng tới bao nhiêu nhãn gold v3 (phải ~0: luật không được trái quy ước gold) ----
    gold_hits = Counter()
    gold_examples = defaultdict(list)
    for g in read_jsonl(GOLD_FILE):
        for e in g["entities"]:
            _, rule = clean_entity(e, g["full_text"])
            if rule:
                gold_hits[rule] += 1
                gold_examples[rule].append(e["text"])
    report["gold_v3_entities_touched"] = {r: {"count": n, "top": Counter(gold_examples[r]).most_common(8)}
                                          for r, n in sorted(gold_hits.items())}
    print("== Nhãn gold v3 bị luật đụng tới (128.328 thực thể):")
    for r, v in report["gold_v3_entities_touched"].items():
        print(f"   {r:18s} {v['count']:4d}  {v['top']}")

    # ---- 2. F1 trước/sau trên val/test (dự đoán của stage test, cùng checkpoint) ----
    report["f1_before_after"] = {}
    for split in ("val", "test"):
        arts = {a["article_id"]: a for a in read_jsonl(SPLITS_DIR / f"{split}.jsonl")}
        before, after, gold = [], [], []
        for r in read_jsonl(run_dir / f"{split}_predictions.jsonl"):
            a = arts[r["article_id"]]
            ents = [{"text": a["full_text"][s:e], "label": l, "start_char": s, "end_char": e} for s, e, l in r["pred"]]
            before.append(as_spans(ents))
            after.append(as_spans(clean_article(ents, a["full_text"])[0]))
            gold.append(as_spans(a["entities"]))
        mb, ma = span_metrics(before, gold), span_metrics(after, gold)
        report["f1_before_after"][split] = {"before": mb, "after": ma}
        print(f"== {split}: micro P/R/F1 {mb['micro']['precision']:.4f}/{mb['micro']['recall']:.4f}/"
              f"{mb['micro']['f1']:.4f} -> {ma['micro']['precision']:.4f}/{ma['micro']['recall']:.4f}/"
              f"{ma['micro']['f1']:.4f} | macro {mb['macro_f1']:.4f} -> {ma['macro_f1']:.4f}")

    # ---- 3. làm sạch toàn bộ silver ----
    sys.path.insert(0, str(ROOT / "src"))
    from ner_common import build_full_text
    texts = {}
    for p in sorted((DATA_DIR / "silver").glob("*.jsonl")):
        for a in read_jsonl(p):
            texts[a["article_id"]] = build_full_text(a)
    src = SILVER_NER_DIR / f"entities_{args.model}_{args.run}.jsonl"
    dst = SILVER_NER_DIR / f"entities_{args.model}_{args.run}_clean.jsonl"
    total_rules, examples = Counter(), defaultdict(list)
    n_before = n_after = 0
    labels_before, labels_after = Counter(), Counter()
    with open(dst, "w", encoding="utf-8") as fo:
        for r in read_jsonl(src):
            text = texts[r["article_id"]]
            kept, dropped, rules = clean_article(r["entities"], text)
            total_rules += rules
            for e in dropped + [k for k in kept if k.get("rule")]:
                shown = e.get("orig_text", e["text"])
                en = e["end_char"]
                s = en - len(shown)
                examples[e["rule"]].append(
                    f"{text[max(0, s - 35):s]}【{shown}】{text[en:en + 25]}".replace("\n", " ")
                    + (f"  -> {e['text']}" if "orig_text" in e else "")
                    + (f"  -> {e['label']}" if "orig_label" in e else ""))
            n_before += len(r["entities"])
            n_after += len(kept)
            labels_before.update(e["label"] for e in r["entities"])
            labels_after.update(e["label"] for e in kept)
            fo.write(json.dumps({**r, "entity_count": len(kept), "entities": kept, "dropped": dropped},
                                ensure_ascii=False) + "\n")
    random.seed(0)
    report["silver"] = {
        "entities_before": n_before, "entities_after": n_after, "changed_by_rule": dict(total_rules.most_common()),
        "labels_before": dict(labels_before.most_common()), "labels_after": dict(labels_after.most_common()),
        "examples": {k: random.sample(v, min(args.examples, len(v))) for k, v in sorted(examples.items())},
        "output_file": str(dst.relative_to(ROOT)),
    }
    print(f"\n== Silver: {n_before} -> {n_after} thực thể ({n_before - n_after} bị bỏ); sửa theo luật:")
    for k, n in sorted(total_rules.items()):
        print(f"   {k:18s} {n:6d}")
        for ex in report["silver"]["examples"][k]:
            print(f"        {ex}")
    out = run_dir / "silver_clean_report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n[+] {dst}\n[+] {out}")


if __name__ == "__main__":
    main()
