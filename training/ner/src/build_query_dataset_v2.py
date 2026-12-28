"""
================================================================================
QUERY NER v2: câu hỏi ngắn tiếng Việt (6 nhãn theo docs/NER_GUIDELINE.md v1.1)
================================================================================
Nguồn: data/query_v2/src/*.txt (cú pháp bên dưới). Kết quả: data/query_splits_v2/{train,val,test}.jsonl
+ query_split_report.json + qc_warnings.tsv. Không đụng tới data/query_splits/ (bản v1).

Cú pháp file nguồn
  @ <group_id> | <chủ đề> | <free | svNNN> [| ambig]
  S: câu viết hoa chuẩn, thực thể [tên|NHÃN]           -> + 1 bản viết thường sinh TỰ ĐỘNG (giữ span)
  L: câu viết thường do người viết diễn đạt lại          (phải toàn chữ thường)
  M: câu viết tắt / teencode / viết hoa lộn xộn
  {chuỗi}  = cố ý KHÔNG gán (từ thường trùng tên riêng trong nhóm, vd {sapo} = phần tóm tắt bài)
  # ...    = chú thích
Một nhóm = một câu hỏi / một sự kiện; mọi biến thể của nhóm nằm chung một split.

Kiểm tra (lỗi cứng -> dừng, không ghi file):
  - span khớp ranh giới unit (\\w+|[^\\w\\s]), không rỗng, không dính dấu câu/khoảng trắng hai đầu, <= 16 âm tiết
  - S: viết hoa chuẩn; L: toàn chữ thường
  - luật guideline: apply_guideline_rules + clean_spans_for_article không được đổi gì (câu S nguyên dạng;
    câu L/M: kiểm tra stoplist + danh xưng/chức danh đầu span không phân biệt hoa thường)
  - nhất quán trong nhóm: chuỗi đã gán ở biến thể này mà xuất hiện ở biến thể khác thì phải được gán
    (hoặc đánh dấu {..}); nhãn cùng chuỗi trong nhóm phải giống nhau trừ nhóm "ambig"
  - BIO -> span khôi phục 100%
Cảnh báo (qc_warnings.tsv, phải xét hết): tên riêng phổ biến của gold v3 / của chính bộ dữ liệu xuất hiện
mà không được gán. Cảnh báo đã xét là đúng (không phải thực thể) ghi vào data/query_v2/qc_allow.tsv.
================================================================================
"""
import json
import random
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent
ROOT = SRC_DIR.parent
sys.path.insert(0, str(SRC_DIR))
from ner_common import apply_guideline_rules, STOPLIST, STOP_PATTERNS, MAX_SPAN_WORDS  # noqa: E402
from clean_dataset import clean_spans_for_article, PREFIX_REGEX, KINSHIP_REGEX  # noqa: E402

QDIR = ROOT / "data" / "query_v2"
SRC_FILES = QDIR / "src"
ALLOW_FILE = QDIR / "qc_allow.tsv"
GOLD = ROOT / "data" / "labeling_v3" / "ner_gold_v3.jsonl"
OUT_DIR = ROOT / "data" / "query_splits_v2"
LABELS = {"PER", "ORG", "LOC", "EVENT", "DOC", "PRODUCT"}
UNIT_RE = re.compile(r"\w+|[^\w\s]")
TAG_RE = re.compile(r"\[([^\[\]|]+)\|([A-Z]+)\]|\{([^{}]+)\}")
SPLIT_RATIO = (0.70, 0.15, 0.15)
SEED = 42
STYLE = {"S": "standard", "L": "all_lowercase", "M": "messy"}
END_PUNCT = "?.!…"


def nfc(s):
    return unicodedata.normalize("NFC", s)


class QErr(Exception):
    pass


# ------------------------------------------------------------------------------
# 1. ĐỌC FILE NGUỒN
# ------------------------------------------------------------------------------
def parse_tagged(raw):
    """'[U23 Việt Nam|ORG] thắng {sapo}' -> (text, entities, explicit_O_spans)"""
    out, ents, neg, pos, last = [], [], [], 0, 0
    for m in TAG_RE.finditer(raw):
        pre = raw[last:m.start()]
        out.append(pre)
        pos += len(pre)
        if m.group(3) is not None:
            t = m.group(3)
            neg.append((pos, pos + len(t)))
        else:
            t, lab = m.group(1), m.group(2)
            if lab not in LABELS:
                raise QErr(f"nhãn lạ {lab!r}")
            ents.append({"text": t, "label": lab, "start_char": pos, "end_char": pos + len(t)})
        out.append(t)
        pos += len(t)
        last = m.end()
    out.append(raw[last:])
    text = "".join(out)
    if re.search(r"[\[\]{}|]", text):
        raise QErr("còn ký tự thẻ [ ] { } | chưa đóng")
    return text, ents, neg


def read_sources():
    groups, cur = [], None
    for f in sorted(SRC_FILES.glob("*.txt")):
        for ln, line in enumerate(open(f, encoding="utf-8"), 1):
            line = nfc(line.rstrip("\n")).strip()
            if not line or line.startswith("#"):
                continue
            where = f"{f.name}:{ln}"
            if line.startswith("@"):
                parts = [p.strip() for p in line[1:].split("|")]
                if len(parts) < 3:
                    raise QErr(f"{where}: header cần 'id | chủ đề | nguồn'")
                cur = {"group_id": parts[0], "category": parts[1], "source": parts[2],
                       "ambig": "ambig" in parts[3:], "file": f.name, "lines": []}
                groups.append(cur)
                continue
            if line[:2] not in ("S:", "L:", "M:"):
                raise QErr(f"{where}: dòng phải bắt đầu bằng S:/L:/M:")
            if cur is None:
                raise QErr(f"{where}: thiếu header @")
            cur["lines"].append((line[0], line[2:].strip(), where))
    ids = Counter(g["group_id"] for g in groups)
    dup = [k for k, v in ids.items() if v > 1]
    if dup:
        raise QErr(f"trùng group_id: {dup[:10]}")
    return groups


# ------------------------------------------------------------------------------
# 2. KIỂM TRA TỪNG CÂU
# ------------------------------------------------------------------------------
def check_span_shape(text, e):
    s, t = e["start_char"], e["end_char"]
    span = text[s:t]
    if not span or span != span.strip():
        raise QErr(f"span có khoảng trắng hai đầu: {span!r}")
    tail_ok = span[-1].isalnum() or span[-1] in ")+™" or (span[-1] == "." and re.search(r"(^|[\s.])\w\.$", span))
    if not (span[0].isalnum() and tail_ok):
        raise QErr(f"span dính dấu câu ở đầu/cuối: {span!r}")
    if (s > 0 and (text[s - 1].isalnum() or text[s - 1] == "_")) or (t < len(text) and (text[t].isalnum() or text[t] == "_")):
        raise QErr(f"span cắt giữa một đơn vị: {span!r}")
    if len(span.split()) > MAX_SPAN_WORDS:
        raise QErr(f"span > {MAX_SPAN_WORDS} âm tiết: {span!r}")


# Ngoại lệ có ngữ cảnh cho STOPLIST (STOPLIST không xét ngữ cảnh): "VND" là tiền tệ -> không gán, nhưng
# VND cũng là mã cổ phiếu VNDirect -> ORG (guideline mục 2: mã cổ phiếu là ORG). Chỉ cho phép đúng cặp (chuỗi, nhãn).
# "Sapo" trong STOPLIST vì G7 (nhãn mẫu "Sapo:" của bài báo); công ty phần mềm Sapo vẫn là ORG.
STOPLIST_CONTEXT_OK = {("vnd", "ORG"), ("sapo", "ORG")}


def context_ok(e):
    """Ngoại lệ có chủ đích cho luật dùng chung của ner_common:
    - ("vnd", ORG): mã cổ phiếu VNDirect (xem trên).
    - ORG "Bệnh viện X": STOP_PATTERNS ^(bệnh|...)\\b (chặn tên bệnh) khớp nhầm cả "Bệnh viện ...";
      guideline mục 2 gán ORG cho bệnh viện có tên ("bệnh viện" đứng một mình vẫn bị STOPLIST chặn)."""
    low = e["text"].lower()
    return (low, e["label"]) in STOPLIST_CONTEXT_OK or (e["label"] == "ORG" and low.startswith("bệnh viện "))


def check_guideline(text, ents, style):
    keyed = [(e["start_char"], e["end_char"], e["label"]) for e in ents]
    for e in ents:
        low = e["text"].lower()
        if context_ok(e):
            continue
        if low in STOPLIST or any(rx.search(e["text"]) for rx in STOP_PATTERNS):
            raise QErr(f"span thuộc danh sách không gán: {e['text']!r}")
        if e["label"] == "PER" and (PREFIX_REGEX.match(e["text"]) or KINSHIP_REGEX.match(e["text"])):
            if e["text"] not in ("Bác Hồ",):
                raise QErr(f"PER kèm danh xưng/chức danh: {e['text']!r}")
        if e["label"] == "DOC" and not re.search(r"\d", e["text"]) and not re.match(
                r"(?i)(luật|bộ luật|hiến pháp|hiệp định|công ước|điều lệ|hiệp ước)\s+\S", e["text"]):
            raise QErr(f"DOC không số hiệu và không phải tên luật: {e['text']!r}")
    if style == "standard":
        kept, _ = apply_guideline_rules([dict(e) for e in ents if not context_ok(e)])
        kept += [e for e in ents if context_ok(e)]
        kept.sort(key=lambda e: e["start_char"])
        if [(e["start_char"], e["end_char"], e["label"]) for e in kept] != keyed:
            raise QErr(f"apply_guideline_rules đổi nhãn/bỏ span: {keyed} -> "
                       f"{[(e['text'], e['label']) for e in kept]}")
    cleaned, _ = clean_spans_for_article(text, [dict(e) for e in ents])
    if sorted((e["start_char"], e["end_char"], e["label"]) for e in cleaned) != sorted(keyed):
        raise QErr(f"clean_spans_for_article đổi span: {[(e['text'], e['label']) for e in ents]} -> "
                   f"{[(e['text'], e['label']) for e in cleaned]}")


def check_casing(text, style):
    if style == "all_lowercase" and text != text.lower():
        raise QErr("câu L phải toàn chữ thường")
    first = text.split()[0] if text.split() else ""
    # cho phép tên riêng viết thường chữ đầu theo thương hiệu: "iPhone", "eTax"
    if style == "standard" and not first[:1].isupper() and not first[:1].isdigit() and not any(c.isupper() for c in first):
        raise QErr("câu S phải viết hoa đầu câu")


def bio(units, ents):
    tags, ei, prev = [], 0, None
    for s, e in units:
        while ei < len(ents) and ents[ei]["end_char"] <= s:
            ei += 1
        if ei < len(ents) and ents[ei]["start_char"] < e:
            tags.append(("I-" if prev == ei else "B-") + ents[ei]["label"])
            prev = ei
        else:
            tags.append("O")
            prev = None
    return tags


def spans_from_bio(units, tags):
    spans, cur = [], None
    for (s, e), t in zip(units, tags):
        if t.startswith("B-") or (t.startswith("I-") and (cur is None or cur[2] != t[2:])):
            if cur:
                spans.append(tuple(cur))
            cur = [s, e, t[2:]]
        elif t.startswith("I-"):
            cur[1] = e
        else:
            if cur:
                spans.append(tuple(cur))
            cur = None
    if cur:
        spans.append(tuple(cur))
    return spans


def make_record(text, ents, style, variant):
    ents = sorted(ents, key=lambda e: e["start_char"])
    for a, b in zip(ents, ents[1:]):
        if a["end_char"] > b["start_char"]:
            raise QErr(f"chồng lấn {a['text']!r} / {b['text']!r}")
    units = [(m.start(), m.end()) for m in UNIT_RE.finditer(text)]
    tags = bio(units, ents)
    if set(spans_from_bio(units, tags)) != {(e["start_char"], e["end_char"], e["label"]) for e in ents}:
        raise QErr("BIO không khôi phục được span")
    return {"full_text": text, "casing_style": style, "variant": variant, "has_entity": bool(ents),
            "entities": [{k: e[k] for k in ("text", "label", "start_char", "end_char")} for e in ents],
            "units": [text[s:e] for s, e in units], "unit_offsets": [[s, e] for s, e in units],
            "unit_tags": tags}


def auto_lower(text, ents):
    """Bản viết thường tất định: lower() toàn câu + bỏ dấu kết câu (ngoài span). Độ dài giữ nguyên -> span giữ nguyên."""
    low = text.lower()
    if len(low) != len(text):
        raise QErr("lower() đổi độ dài chuỗi")
    end = len(low)
    last_ent = max((e["end_char"] for e in ents), default=0)
    while end > last_ent and (low[end - 1] in END_PUNCT or low[end - 1].isspace()):
        end -= 1
    low = low[:end]
    return low, [{**e, "text": low[e["start_char"]:e["end_char"]]} for e in ents]


# ------------------------------------------------------------------------------
# 3. NHẤT QUÁN TRONG NHÓM + CẢNH BÁO SÓT
# ------------------------------------------------------------------------------
def find_all(hay, needle):
    out, p = [], hay.find(needle)
    while p >= 0:
        q = p + len(needle)
        if (p == 0 or not hay[p - 1].isalnum()) and (q == len(hay) or not hay[q].isalnum()):
            out.append((p, q))
        p = hay.find(needle, p + 1)
    return out


def covered(spans, p, q):
    return any(a <= p and q <= b for a, b in spans) or any(a < q and p < b for a, b in spans)


def check_group(g, recs):
    lex = defaultdict(set)
    for r, _neg in recs:
        for e in r["entities"]:
            lex[e["text"].lower()].add(e["label"])
    if not g["ambig"]:
        multi = {k: v for k, v in lex.items() if len(v) > 1}
        if multi:
            raise QErr(f"cùng chuỗi khác nhãn trong nhóm (thêm '| ambig' nếu cố ý): {multi}")
    for r, neg in recs:
        low = r["full_text"].lower()
        spans = [(e["start_char"], e["end_char"]) for e in r["entities"]] + neg
        for t in lex:
            for p, q in find_all(low, t):
                if not covered(spans, p, q):
                    raise QErr(f"{r['full_text']!r}: {t!r} đã gán ở biến thể khác nhưng ở đây không gán")


def load_gazetteer(dataset_lex):
    cnt = defaultdict(Counter)
    for line in open(GOLD, encoding="utf-8"):
        a = json.loads(line)
        for e in a["entities"]:
            cnt[nfc(e["text"]).lower()][e["label"]] += 1
    gaz = {}
    for t, c in cnt.items():
        n = sum(c.values())
        lab, k = c.most_common(1)[0]
        if n >= 5 and k / n >= 0.9 and len(t.split()) >= 2 and t not in STOPLIST:
            gaz[t] = (lab, "gold")
    for t, lab in dataset_lex.items():
        if len(t) >= 2 and t not in STOPLIST:  # gồm cả viết tắt 2 ký tự: vn, hn, fb, mu
            gaz.setdefault(t, (lab, "dataset"))
    return gaz


def missed_mentions(rows, gaz, allow):
    keys = sorted(gaz, key=len, reverse=True)
    rx = re.compile(r"(?<!\w)(" + "|".join(map(re.escape, keys)) + r")(?!\w)")
    warns = []
    for r in rows:
        low = r["full_text"].lower()
        spans = [(e["start_char"], e["end_char"]) for e in r["entities"]] + r["_neg"]
        ok_spans = [(p, q) for t, ctx in allow for p, q in find_all(low, ctx)]  # vd ("nhật", "cập nhật")
        for m in rx.finditer(low):
            t = m.group(1)
            if (t, "") in allow or covered(spans, m.start(), m.end()):
                continue
            if any(p <= m.start() and m.end() <= q for p, q in ok_spans):
                continue
            warns.append((r["query_id"], r["group_id"], t, gaz[t][0], gaz[t][1], r["full_text"]))
    return warns


# ------------------------------------------------------------------------------
# 4. CHIA SPLIT
# ------------------------------------------------------------------------------
def event_clusters(groups, rows, jaccard=0.6):
    """Gộp nhóm thành cụm sự kiện (union-find) để các câu cùng sự kiện luôn chung split:
    cùng bài silver | có câu mang CÙNG tập thực thể (>= 2 thực thể) | có câu gần trùng (Jaccard âm tiết >= 0,6)."""
    parent = {g["group_id"]: g["group_id"] for g in groups}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    first = {}
    for g in groups:
        if g["source"].startswith("sv"):
            union(g["group_id"], first.setdefault(g["source"], g["group_id"]))
    by_ents = {}
    for r in rows:
        k = frozenset((e["text"].lower(), e["label"]) for e in r["entities"])
        if len(k) >= 2:
            union(r["group_id"], by_ents.setdefault(k, r["group_id"]))
    syl = [(r["group_id"], set(re.findall(r"\w+", r["full_text"].lower()))) for r in rows]
    for i in range(len(syl)):
        gi, a = syl[i]
        for j in range(i + 1, len(syl)):
            gj, b = syl[j]
            if gi != gj and len(a & b) / len(a | b) >= jaccard:
                union(gi, gj)
    return {gid: find(gid) for gid in parent}


def split_groups(groups, seed=SEED, unit_of=None):
    """Đơn vị chia = cụm sự kiện (event_clusters); mặc định mỗi nhóm/bài silver là một đơn vị."""
    if unit_of is None:
        unit_of = {g["group_id"]: (g["source"] if g["source"].startswith("sv") else g["group_id"]) for g in groups}
    by_cat = defaultdict(set)
    for g in groups:
        by_cat[g["category"]].add(unit_of[g["group_id"]])
    rng = random.Random(seed)
    unit_split = {}
    for cat in sorted(by_cat):
        ids = sorted(u for u in by_cat[cat] if u not in unit_split)
        rng.shuffle(ids)
        n = len(ids)
        n_tr = round(n * SPLIT_RATIO[0])
        n_va = round(n * SPLIT_RATIO[1])
        for i, u in enumerate(ids):
            unit_split[u] = "train" if i < n_tr else ("val" if i < n_tr + n_va else "test")
    return {gid: unit_split[u] for gid, u in unit_of.items()}


def describe(rows):
    lab = Counter(e["label"] for r in rows for e in r["entities"])
    lens = sorted(len(r["units"]) for r in rows) or [0]
    n = max(1, len(rows))
    st = Counter(r["casing_style"] for r in rows)
    return {
        "queries": len(rows), "groups": len({r["group_id"] for r in rows}),
        "entities": sum(lab.values()), "negatives": sum(not r["has_entity"] for r in rows),
        "casing_styles": {k: [v, round(v / n, 3)] for k, v in sorted(st.items())},
        "variants": dict(Counter(r["variant"] for r in rows)),
        "sources": dict(Counter("silver" if r["source"].startswith("sv") else "free" for r in rows)),
        "ambig_queries": sum(r["ambig"] for r in rows),
        "categories": dict(sorted(Counter(r["category"] for r in rows).items())),
        "labels": dict(sorted(lab.items())),
        "labels_by_style": {s: dict(sorted(Counter(e["label"] for r in rows if r["casing_style"] == s
                                                  for e in r["entities"]).items())) for s in sorted(st)},
        "units_p50": lens[len(lens) // 2], "units_p90": lens[int(len(lens) * 0.9)], "units_max": lens[-1],
    }


# ------------------------------------------------------------------------------
# 5. MAIN
# ------------------------------------------------------------------------------
def main():
    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    check_only = "--check" in sys.argv
    groups = read_sources()
    errors, rows = [], []
    for g in groups:
        recs = []
        try:
            for kind, raw, where in g["lines"]:
                try:
                    text, ents, neg = parse_tagged(raw)
                    style = STYLE[kind]
                    check_casing(text, style)
                    for e in ents:
                        check_span_shape(text, e)
                    check_guideline(text, ents, style)
                    variant = {"S": "original", "L": "paraphrase", "M": "messy"}[kind]
                    recs.append((make_record(text, ents, style, variant), neg))
                    if kind == "S":
                        lt, le = auto_lower(text, ents)
                        lneg = [(a, b) for a, b in neg if b <= len(lt)]
                        recs.append((make_record(lt, le, "all_lowercase", "auto_lower"), lneg))
                except QErr as ex:
                    raise QErr(f"{where}: {ex}")
            if not any(k == "S" for k, _, _ in g["lines"]):
                raise QErr(f"{g['file']} nhóm {g['group_id']}: thiếu câu S")
            check_group(g, recs)
        except QErr as ex:
            errors.append(f"[{g['group_id']}] {ex}")
            continue
        seen = set()
        for r, neg in recs:
            key = r["full_text"]
            if key in seen:
                continue  # bản auto_lower trùng nguyên văn câu L/M -> bỏ
            seen.add(key)
            r.update(group_id=g["group_id"], category=g["category"], source=g["source"], ambig=g["ambig"], _neg=neg)
            rows.append(r)

    if errors:
        print(f"[!] {len(errors)} lỗi cứng:")
        for e in errors:
            print("   ", e)
        raise SystemExit(1)

    # trùng câu giữa các nhóm
    dup = Counter(r["full_text"].lower().rstrip(END_PUNCT + " ") for r in rows)
    dups = [k for k, v in dup.items() if v > 1]
    texts_group = defaultdict(set)
    for r in rows:
        texts_group[r["full_text"].lower().rstrip(END_PUNCT + " ")].add(r["group_id"])
    cross = {k: v for k, v in texts_group.items() if len(v) > 1}
    if cross:
        print(f"[!] {len(cross)} câu trùng giữa các nhóm: {list(cross.items())[:5]}")
        raise SystemExit(1)

    for i, r in enumerate(rows, 1):
        r["query_id"] = f"qv2_{i:05d}"

    # cảnh báo sót
    dlex = defaultdict(Counter)
    for r in rows:
        for e in r["entities"]:
            dlex[e["text"].lower()][e["label"]] += 1
    dataset_lex = {t: c.most_common(1)[0][0] for t, c in dlex.items()}
    gaz = load_gazetteer(dataset_lex)
    allow = set()  # (chuỗi, ngữ cảnh); ngữ cảnh "" = bỏ qua mọi nơi
    if ALLOW_FILE.exists():
        for line in open(ALLOW_FILE, encoding="utf-8"):
            if line.strip() and not line.startswith("#"):
                cols = [nfc(c.strip()).lower() for c in line.rstrip("\n").split("\t")]
                allow.add((cols[0], cols[1] if len(cols) > 1 else ""))
    warns = missed_mentions(rows, gaz, allow)
    QDIR.mkdir(parents=True, exist_ok=True)
    with open(QDIR / "qc_warnings.tsv", "w", encoding="utf-8") as f:
        f.write("query_id\tgroup_id\tchuỗi\tnhãn_gợi_ý\tnguồn\tcâu\n")
        for w in warns:
            f.write("\t".join(w) + "\n")

    st = Counter(r["casing_style"] for r in rows)
    print(f"[*] {len(groups)} nhóm, {len(rows)} câu | " + ", ".join(f"{k} {v} ({v / len(rows):.1%})" for k, v in sorted(st.items())))
    print(f"[*] cảnh báo sót: {len(warns)} -> {QDIR / 'qc_warnings.tsv'}")
    if check_only:
        return

    # Chọn seed chia (0..199) để tỷ lệ từng nhãn ở val/test gần 15% nhất (phân tầng theo nhãn gold, không dùng model);
    # chủ đề đã được phân tầng sẵn trong split_groups.
    lab_by_group = defaultdict(Counter)
    for r in rows:
        for e in r["entities"]:
            lab_by_group[r["group_id"]][e["label"]] += 1
    total = Counter()
    for c in lab_by_group.values():
        total.update(c)

    def imbalance(assign):
        cnt = {k: Counter() for k in ("train", "val", "test")}
        for gid, c in lab_by_group.items():
            cnt[assign[gid]].update(c)
        return max(abs(cnt[s][lab] / total[lab] - 0.15) for s in ("val", "test") for lab in total)

    clusters = event_clusters(groups, rows)
    n_clu = len(set(clusters.values()))
    print(f"[*] {len(groups)} nhóm -> {n_clu} cụm sự kiện (đơn vị chia split)")
    best_seed = min(range(200), key=lambda sd: (imbalance(split_groups(groups, sd, clusters)), sd))
    assign = split_groups(groups, best_seed, clusters)
    print(f"[*] seed chia = {best_seed} (lệch tỷ lệ nhãn lớn nhất ở val/test: {imbalance(assign):.3f})")
    splits = defaultdict(list)
    for r in rows:
        splits[assign[r["group_id"]]].append(r)
    gsets = {k: {r["group_id"] for r in v} for k, v in splits.items()}
    assert not (gsets["train"] & gsets["val"]) and not (gsets["train"] & gsets["test"]) and not (gsets["val"] & gsets["test"])
    briefs = {k: {r["source"] for r in v if r["source"].startswith("sv")} for k, v in splits.items()}
    assert not (briefs["train"] & briefs["test"]) and not (briefs["train"] & briefs["val"])

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name in ("train", "val", "test"):
        with open(OUT_DIR / f"{name}.jsonl", "w", encoding="utf-8") as f:
            for r in splits[name]:
                o = {k: v for k, v in r.items() if not k.startswith("_")}
                f.write(json.dumps(o, ensure_ascii=False) + "\n")
    report = {
        "dataset": "Vietnamese Short Query NER v2", "guideline": "docs/NER_GUIDELINE.md v1.1",
        "unit_regex": r"\w+|[^\w\s]",
        "split": f"theo cụm sự kiện ({n_clu} cụm từ {len(groups)} nhóm: cùng bài silver / cùng tập thực thể >= 2 / "
                 f"câu Jaccard âm tiết >= 0,6), phân tầng theo chủ đề, 70/15/15, "
                 f"seed {best_seed} = seed 0..199 cân bằng tỷ lệ nhãn ở val/test nhất",
        "qc": {"hard_errors": 0, "missed_mention_warnings_unresolved": len(warns), "allowlist_size": len(allow)},
        "splits": {k: describe(splits[k]) for k in ("train", "val", "test")},
        "overall": describe(rows),
    }
    (OUT_DIR / "query_split_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for k in ("train", "val", "test"):
        d = report["splits"][k]
        print(f"[+] {k}: {d['queries']} câu / {d['groups']} nhóm, {d['entities']} thực thể, {d['negatives']} câu âm")
    print(f"[+] -> {OUT_DIR}")


if __name__ == "__main__":
    main()
