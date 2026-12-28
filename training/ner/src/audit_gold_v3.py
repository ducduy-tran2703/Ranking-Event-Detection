"""
================================================================================
QUÉT LỖI HỆ THỐNG TRÊN ner_gold_v2 THEO GUIDELINE v1.1 (chỉ báo cáo, KHÔNG sửa dữ liệu)
================================================================================
Mỗi luật sinh "đề xuất sửa" (op) cho từng span; bước ghép thành ner_gold_v3 làm riêng sau khi duyệt.

Luật (chỉ dựa trên guideline + văn bản, KHÔNG dựa vào dự đoán của model -> áp được cho cả test):
  R1 desc_prefix   LOC bắt đầu bằng danh từ mô tả (thủ đô, vùng, khu vực, bờ biển, ngoại ô) -> bỏ phần đó
                   ("thủ đô Praha" -> "Praha")
  R2 comma_split   LOC/ORG có dấu phẩy phân cấp -> tách mỗi cấp một span (G10)
                   ("xã A, huyện B" -> 2 LOC; "Cục X, Bộ Y" -> 2 ORG; giữ "Sở Văn hóa, Thể thao và Du lịch")
  R3 per_title     PER bắt đầu bằng tước hiệu / tên nhóm ("Hoàng thân X", "Vua X", "Nhóm X") -> bỏ phần đó
  R4 omit_article  chuỗi đã được gán (một nhãn duy nhất) trong bài nhưng lần xuất hiện khác bị bỏ sót -> thêm
  R5 omit_corpus   chuỗi >= 2 âm tiết được gán >= 30 lần, >= 95% cùng nhãn, bị bỏ sót ở bài khác -> thêm
Chỉ liệt kê để xem tay (không có op): PER chứa dấu phẩy, span nguồn "propagated".

Cách dùng:
  python src/audit_gold_v3.py [--examples 15]
Đầu ra: results/audit_v3/{proposals.jsonl, summary.json}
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

from ner_common import ROOT, V2_DIR, is_sentence_initial, capitalized_neighbor, NAME_FORMING_HEADS
from prepare_ner_data import OUT_DIR as SPLIT_DIR

GOLD_FILE = V2_DIR / "ner_gold_v2.jsonl"
OUT_DIR = ROOT / "results" / "audit_v3"

DESC_PREFIX_RE = re.compile(r"^(thủ đô|vùng|khu vực|bờ biển|ngoại ô)\s+", re.IGNORECASE)
DESC_KEEP = {"Vùng Vịnh"}
PLACE_TYPE_RE = re.compile(r"^(vịnh|sông|châu|đảo|quần đảo|núi|miền|biển|đồng bằng|cao nguyên|thung lũng)"
                           r" [A-ZĐÀ-Ỹ]")
ORG_HEADS = ("Bộ", "Sở", "Đại học", "Học viện", "Công an", "UBND", "Ủy ban", "Uỷ ban", "Tổng cục", "Cục",
             "Viện", "Tập đoàn", "Bệnh viện", "Trường", "Ngân hàng", "Tòa án", "Toà án", "TAND", "VKSND",
             "Quân khu", "Bộ Tư lệnh", "Đảng bộ", "Tỉnh ủy", "Thành ủy", "Hội đồng", "HĐND", "Liên đoàn",
             "Hiệp hội", "Tổng công ty", "Công ty", "Đài", "Báo", "Văn phòng", "Ban", "Phòng", "Khoa",
             "Trung tâm", "Chi cục", "Vụ", "Đoàn", "Hội", "Tổng Liên đoàn", "Kho bạc", "Cảng vụ", "Bộ đội")
ORG_HEAD_RE = re.compile(r"^(" + "|".join(sorted(map(re.escape, ORG_HEADS), key=len, reverse=True)) + r")\b")
LOC_NEXT_RE = re.compile(r"^(xã|phường|huyện|quận|tỉnh|thành phố|thị xã|thị trấn|TP|P\.|Q\.|[A-ZĐÀ-Ỹ])")
PER_PREFIX_RE = re.compile(r"^(Hoàng thân|Vua|Nữ hoàng|Quốc vương|Hoàng tử|Công chúa|Thái tử|Giáo hoàng|"
                           r"Hòa thượng|Hoà thượng|Thượng tọa|Nhóm)\s+(?=[A-ZĐÀ-Ỹ])")
GENERIC_ORG_RE = re.compile(r"^(UBND|HĐND|Ủy ban nhân dân|Hội đồng nhân dân|Ban Chấp hành|Ban Thường vụ|Sở|Bộ|"
                            r"Cục|Viện|Quỹ|Công an|Đảng ủy|Tỉnh ủy|Thành ủy)"
                            r"( (tỉnh|huyện|xã|thành phố|phường|quận|thị xã|TP))?$")
# guideline v1.1 mục 3: danh từ chung viết hoa theo thói quen -> không gán khi đứng một mình
NEVER_LABEL = {"Tổ quốc", "Tổ Quốc", "Thủ đô", "Thủ Đô"}
# guideline mục 2 + 7 + G6: chuỗi có nhãn cố định -> bỏ sót được thêm mà không cần model xác nhận
FIXED_LABEL = {"Quốc hội": "ORG", "Chính phủ": "ORG", "Bộ Chính trị": "ORG", "Ban Bí thư": "ORG",
               "Ban Chấp hành Trung ương": "ORG", "Trung ương Đảng": "ORG", "Mặt trận Tổ quốc Việt Nam": "ORG",
               "Liên Hợp Quốc": "ORG", "ASEAN": "ORG", "EU": "ORG", "FIFA": "ORG", "APEC": "ORG",
               "Quốc khánh": "EVENT", "Tết": "EVENT"}
AMBIGUOUS_SINGLE = {"Anh", "Trung", "Nam", "Bắc", "Đông", "Tây", "Việt", "Kim", "Ân", "Cục", "Sở", "Bộ", "Hội"}


def load_splits():
    split_of = {}
    for s in ("train", "val", "test"):
        with open(SPLIT_DIR / f"{s}.jsonl", encoding="utf-8") as f:
            for line in f:
                split_of[json.loads(line)["article_id"]] = s
    return split_of


def span(e):
    return {"text": e["text"], "label": e["label"], "start_char": e["start_char"], "end_char": e["end_char"]}


def make(text, s, e, label):
    while s < e and text[s] in " ,;":
        s += 1
    while e > s and text[e - 1] in " ,;":
        e -= 1
    return {"text": text[s:e], "label": label, "start_char": s, "end_char": e}


# ------------------------------------------------------------------------------
# R1-R3: sửa span có sẵn
# ------------------------------------------------------------------------------
def r1_desc_prefix(text, e):
    if e["label"] != "LOC" or e["text"] in DESC_KEEP:
        return None
    m = DESC_PREFIX_RE.match(e["text"])
    if not m:
        return None
    rest = e["text"][m.end():]
    # phần còn lại phải tự là một địa danh: bắt đầu bằng chữ hoa ("Praha", "Bắc Bộ") hoặc bằng từ chỉ loại
    # địa danh + tên viết hoa ("vịnh San Francisco", "châu Á"); loại "vùng đất xứ Đoài", "vùng biển phía bắc..."
    # "vùng Thủ đô" (vùng Thủ đô Hà Nội) là tên vùng: bỏ "vùng" sẽ còn "Thủ đô" - thuộc NEVER_LABEL -> giữ nguyên
    if not rest or rest in ("Vịnh",) or rest in NEVER_LABEL or not (rest[0].isupper() or PLACE_TYPE_RE.match(rest)):
        return None
    return [make(text, e["start_char"] + m.end(), e["end_char"], "LOC")]


def r2_comma_split(text, e):
    if e["label"] not in ("LOC", "ORG") or ", " not in e["text"]:
        return None
    cuts, pos = [], 0
    while True:
        i = e["text"].find(", ", pos)
        if i < 0:
            break
        nxt = e["text"][i + 2:]
        ok = ORG_HEAD_RE.match(nxt) if e["label"] == "ORG" else LOC_NEXT_RE.match(nxt)
        if ok:
            cuts.append(i)
        pos = i + 2
    if not cuts:
        return None
    pieces, start = [], 0
    for c in cuts:
        pieces.append((start, c))
        start = c + 2
    pieces.append((start, len(e["text"])))
    out = [make(text, e["start_char"] + a, e["start_char"] + b, e["label"]) for a, b in pieces]
    return [p for p in out if p["text"]]


def r3_per_title(text, e):
    if e["label"] != "PER":
        return None
    m = PER_PREFIX_RE.match(e["text"])
    if not m:
        return None
    return [make(text, e["start_char"] + m.end(), e["end_char"], "PER")]


# ------------------------------------------------------------------------------
# R4-R5: bỏ sót
# ------------------------------------------------------------------------------
def occurrences(text, needle):
    for m in re.finditer(re.escape(needle), text):
        s, e = m.start(), m.end()
        if (s == 0 or not text[s - 1].isalnum()) and (e == len(text) or not text[e].isalnum()):
            yield s, e


def omission_ok(text, s, e, needle, covered):
    """Lọc bảo thủ: không chồng lấn span khác, không nằm giữa tên dài hơn, không sau từ tạo tên."""
    if any(a < e and s < b for a, b in covered):
        return False
    if " " not in needle and (needle in AMBIGUOUS_SINGLE or is_sentence_initial(text, s)):
        return False
    if capitalized_neighbor(text, s, e, covered):
        return False
    before = re.search(r"(\w+) $", text[max(0, s - 30):s])
    if before and before.group(1).lower() in NAME_FORMING_HEADS:
        return False
    # tên chung không kèm tên riêng (guideline mục 2: "UBND/HĐND/Sở/Bộ đứng một mình không kèm tên")
    if GENERIC_ORG_RE.match(needle) or needle in NEVER_LABEL:
        return False
    # nằm trong mẫu "Tiêu đề:" / "Sapo:" / "Nội dung:"
    return text[s:e] not in ("Tiêu đề", "Sapo", "Nội dung")


def strong_corpus_strings(recs):
    """Chuỗi >= 2 âm tiết được gán >= 30 lần, >= 95% cùng một nhãn (cho R5)."""
    corpus_labels = defaultdict(Counter)
    for r in recs:
        for e in r["entities"]:
            corpus_labels[e["text"]][e["label"]] += 1
    return {t: c.most_common(1)[0][0] for t, c in corpus_labels.items()
            if " " in t and sum(c.values()) >= 30 and c.most_common(1)[0][1] / sum(c.values()) >= 0.95}


def find_omissions(text, entities, corpus_strong):
    """R4 + R5: trả về [(rule, span mới)] cho các lần xuất hiện bị bỏ sót."""
    covered = [(e["start_char"], e["end_char"]) for e in entities]
    by_text = defaultdict(set)
    for e in entities:
        by_text[e["text"]].add(e["label"])
    cands = {t: next(iter(ls)) for t, ls in by_text.items() if len(ls) == 1}
    rule_of = {t: "R4_omit_article" for t in cands}
    for t, l in corpus_strong.items():
        if t not in by_text:
            cands[t], rule_of[t] = l, "R5_omit_corpus"
    out = []
    for t, label in cands.items():
        if len(t) < 2:
            continue
        for s, e in occurrences(text, t):
            if omission_ok(text, s, e, t, covered):
                out.append((rule_of[t], {"text": t, "label": label, "start_char": s, "end_char": e}))
                covered.append((s, e))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--examples", type=int, default=15)
    args = ap.parse_args()
    random.seed(0)

    split_of = load_splits()
    recs = [json.loads(l) for l in open(GOLD_FILE, encoding="utf-8")]

    corpus_strong = strong_corpus_strings(recs)

    proposals, counts = [], defaultdict(Counter)
    review = {"per_with_comma": [], "propagated": []}
    for r in recs:
        aid, text, split = r["article_id"], r["full_text"], split_of[r["article_id"]]
        ents = sorted(r["entities"], key=lambda e: e["start_char"])

        # R1-R3 (áp nối tiếp: R3/R1 trước, rồi R2 trên kết quả)
        fixed = []
        for e in ents:
            cur, rules = [span(e)], []
            for rule, fn in (("R1_desc_prefix", r1_desc_prefix), ("R3_per_title", r3_per_title),
                             ("R2_comma_split", r2_comma_split)):
                nxt = []
                for c in cur:
                    res = fn(text, c)
                    if res:
                        rules.append(rule)
                    nxt += res if res else [c]
                cur = nxt
            if rules:
                for rule in rules:
                    counts[rule][split] += 1
                proposals.append({"article_id": aid, "split": split, "rules": rules, "op": "replace",
                                  "old": span(e), "new": cur, "src": e.get("src")})
            fixed += cur
            if e["label"] == "PER" and ", " in e["text"]:
                review["per_with_comma"].append(f"{split} {aid[:8]} {e['text']!r}")
            if e.get("src") == "propagated":
                review["propagated"].append(
                    f"{split} {e['label']} {text[max(0, e['start_char'] - 40):e['start_char']]}[{e['text']}]"
                    f"{text[e['end_char']:e['end_char'] + 40]}".replace("\n", " "))

        # R4 + R5 trên các span đã sửa
        for rule, new in find_omissions(text, fixed, corpus_strong):
            proposals.append({"article_id": aid, "split": split, "rules": [rule], "op": "add",
                              "old": None, "new": [new], "src": None})
            counts[rule][split] += 1

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(OUT_DIR / "proposals.jsonl", "w", encoding="utf-8") as f:
        for p in proposals:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")

    text_of = {r["article_id"]: r["full_text"] for r in recs}
    summary = {"counts": {k: dict(v) for k, v in sorted(counts.items())}, "examples": {},
               "review": {k: {"n": len(v), "sample": random.sample(v, min(40, len(v)))} for k, v in review.items()}}
    print("Số đề xuất theo luật và tập (train / val / test):")
    for rule in sorted(counts):
        c = counts[rule]
        print(f"  {rule:18s} {c['train']:6d} / {c['val']:5d} / {c['test']:5d}   tổng {sum(c.values())}")
    for rule in sorted(counts):
        items = [p for p in proposals if rule in p["rules"]]
        sample = random.sample(items, min(args.examples, len(items)))
        exs = []
        for p in sample:
            t = text_of[p["article_id"]]
            if p["op"] == "add":
                n = p["new"][0]
                exs.append(f"+{n['label']} {t[max(0, n['start_char'] - 45):n['start_char']]}[{n['text']}]"
                           f"{t[n['end_char']:n['end_char'] + 30]}".replace("\n", " "))
            else:
                exs.append(f"{p['old']['label']} {p['old']['text']!r} -> {[x['text'] for x in p['new']]}")
        summary["examples"][rule] = exs
        print(f"\n== {rule} (ví dụ ngẫu nhiên)")
        for x in exs:
            print("   ", x)
    for k, v in summary["review"].items():
        print(f"\n== Cần xem tay: {k} ({v['n']})")
        for x in v["sample"][:args.examples]:
            print("   ", x)
    (OUT_DIR / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nGhi {OUT_DIR / 'proposals.jsonl'} ({len(proposals)} đề xuất) + summary.json")


if __name__ == "__main__":
    main()
