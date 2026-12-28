"""
================================================================================
CHUẨN BỊ DỮ LIỆU HUẤN LUYỆN NER: ner_gold_v2.jsonl -> BIO + chia train/val/test theo thời gian
================================================================================
Hai model đích cần hai dạng đầu vào khác nhau (chi tiết: src/inspect_tokenizers.py):
  - BamiBERT (Qualcomm-AI-Research/BamiBERT): văn bản thô, byte-level BPE. Pre-tokenizer của nó chỉ tách
    theo khoảng trắng và .,!? nên dính "Nam-", "Nam;" -> mất ranh giới thực thể. Vì vậy tách trước thành
    `units` (âm tiết / dấu câu, regex UNIT_RE — tái lập y hệt lúc suy luận, không dùng nhãn).
  - Longformer-PhoBERT (bluenguyen/longformer-phobert-base-4096): BẮT BUỘC tách từ kiểu VnCoreNLP
    ("Hà_Nội"), tokenizer PhoBERT không có offset -> dùng `words` (giữ dạng VnCoreNLP, vd "hoá").

Mọi đơn vị đều lưu offset ký tự trên `full_text`, nên dự đoán của cả hai model đổi được về span ký tự
và chấm điểm trên cùng một thước đo (so với `entities`).

Các bước:
1. Chia theo `published_at`: 80% cũ nhất -> train, 10% tiếp -> val, 10% mới nhất -> test.
2. Tách từ toàn bộ bài bằng VnCoreNLP (gọi thẳng file jar, cần Java; không cần py_vncorenlp),
   căn từng âm tiết về offset văn bản gốc (VnCoreNLP đổi vị trí dấu "hóa" -> "hoá" nên so theo khung chữ);
   ký tự bị bỏ sót thì bù bằng regex.
3. Tách gạch nối giữa hai chữ cái và dấu câu dính cuối âm tiết (quy tắc cố định, cả 3 tập).
4. CHỈ với train: cắt từ tại ranh giới thực thể (VnCoreNLP gộp "Ukraine_Volodymyr_Zelensky",
   "TP.HCM.") để nhãn huấn luyện sạch. Val/test giữ nguyên VnCoreNLP như khi suy luận thật, tránh
   rò rỉ ranh giới gold vào đầu vào; phần thực thể không khôi phục được ghi trong báo cáo.
5. Gán BIO (đơn vị đầu tiên chạm thực thể -> B-, sau đó I-).

Đầu ra: data/ner_splits/{train,val,test}.jsonl + split_report.json

Cách dùng:
  python src/prepare_ner_data.py [--test 50] [--gold data/labeling_v3/ner_gold_v3.jsonl]
  (lần đầu cần tải VnCoreNLP vào tools/vncorenlp/, xem README)
================================================================================
"""

import re
import sys
import json
import argparse
import tempfile
import unicodedata
import subprocess
from pathlib import Path
from datetime import datetime, timezone
from collections import Counter

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from ner_common import ROOT, DATA_DIR, V2_DIR, VALID_LABELS

GOLD_FILE = V2_DIR / "ner_gold_v2.jsonl"
OUT_DIR = DATA_DIR / "ner_splits"
VNCORENLP_DIR = ROOT / "tools" / "vncorenlp"
VNCORENLP_JAR = VNCORENLP_DIR / "VnCoreNLP-1.2.jar"
BIO_LABELS = ["O"] + [f"{p}-{l}" for l in VALID_LABELS for p in ("B", "I")]
SPLIT_RATIOS = (("train", 0.8), ("val", 0.1), ("test", 0.1))
FALLBACK_TOKEN_RE = UNIT_RE = re.compile(r"\w+|[^\w\s]")
# Điểm tách bên trong âm tiết VnCoreNLP (quy tắc cố định, không dùng nhãn -> áp cho cả train/val/test):
# gạch nối giữa hai chữ cái ("Nam-Thái", "NĐ-CP") và dấu câu dính cuối âm tiết ("X.", "HCM.", "Nam;").
# Giữ nguyên số/mã có chữ số ("COVID-19", "30.000.000", "11/7", "100%"), dấu chấm viết tắt giữa từ
# ("TP.HCM") và chữ viết tắt thông dụng ("TP.", "ThS.").
INNER_HYPHEN_RE = re.compile(r"(?<=[^\W\d_])[-–](?=[^\W\d_])")
TRAILING_PUNCT_RE = re.compile(r"(?<=\w)[.,;:!?…\"”’')\]]+$")
ABBREVIATIONS_KEEP = {"TP.", "TX.", "Q.", "P.", "TT.", "ThS.", "TS.", "PGS.", "GS.", "BS.", "St.", "Mr.", "Mrs.", "Dr."}


# ------------------------------------------------------------------------------
# 1. TÁCH TỪ BẰNG VNCORENLP
# ------------------------------------------------------------------------------
def run_vncorenlp(lines):
    """Tách từ một danh sách dòng. Trả về danh sách token (chuỗi, âm tiết nối bằng "_") theo đúng thứ tự."""
    if not VNCORENLP_JAR.exists():
        sys.exit(f"Không thấy {VNCORENLP_JAR}. Tải VnCoreNLP-1.2.jar + models/wordsegmenter/ theo README.")
    with tempfile.TemporaryDirectory() as tmp:
        fin, fout = Path(tmp) / "in.txt", Path(tmp) / "out.txt"
        fin.write_text("\n".join(lines) + "\n", encoding="utf-8")
        # VnCoreNLP tìm thư mục models/ theo thư mục hiện hành -> cwd = thư mục chứa jar
        subprocess.run(["java", "-Xmx2g", "-Dfile.encoding=UTF-8", "-jar", str(VNCORENLP_JAR),
                        "-fin", str(fin), "-fout", str(fout), "-annotators", "wseg"],
                       cwd=VNCORENLP_DIR, check=True, capture_output=True)
        tokens = []
        for row in fout.read_text(encoding="utf-8").splitlines():
            cols = row.split("\t")
            if len(cols) >= 2 and cols[1]:
                tokens.append(cols[1])
        return tokens


def skeleton(s):
    """Bỏ dấu thanh/dấu phụ để so khớp: VnCoreNLP tự đổi vị trí dấu ("hóa" -> "hoá")."""
    return "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))


def _match_at(line, pos, syl):
    """Âm tiết `syl` (dạng VnCoreNLP) có khớp văn bản gốc tại `pos`? Trả về end hoặc None."""
    if line.startswith(syl, pos):
        return pos + len(syl)
    # đổi vị trí dấu có thể làm lệch độ dài NFC 0-1 ký tự
    target = skeleton(syl)
    for n in (len(syl), len(syl) - 1, len(syl) + 1):
        if n > 0 and skeleton(line[pos:pos + n]) == target:
            return pos + n
    return None


def _place(lines, li, pos, sylls):
    """Đặt lần lượt các âm tiết từ (li, pos), chỉ bỏ qua khoảng trắng. Trả về (spans, li, pos) hoặc None."""
    spans = []
    for syl in sylls:
        while li < len(lines):
            line = lines[li]
            while pos < len(line) and line[pos].isspace():
                pos += 1
            if pos < len(line):
                break
            li, pos = li + 1, 0
        if li >= len(lines):
            return None
        end = _match_at(lines[li], pos, syl)
        if end is None:
            return None
        spans.append((li, pos, end, syl))
        pos = end
    return (spans, li, pos) if spans else None


def align_tokens(lines, tokens, stats, resync_window=80):
    """Căn token VnCoreNLP về offset trên từng dòng.

    Trả về, cho mỗi dòng, danh sách từ; mỗi từ là danh sách âm tiết (start, end, dạng_VnCoreNLP).
    Không khớp tại chỗ -> dò tiếp tối đa `resync_window` ký tự trên dòng hiện tại và dòng kế
    (ký tự bị bỏ qua sẽ được bù ở fill_gaps)."""
    words_per_line = [[] for _ in lines]
    li, pos = 0, 0
    for tok in tokens:
        # "_" nối âm tiết; token gốc có sẵn "_" (hiếm) thì thử khớp nguyên chuỗi trước
        candidates = ([[tok]] if "_" in tok else []) + [[x for x in tok.split("_") if x] or [tok]]
        placed = None
        for sylls in candidates:
            placed = _place(lines, li, pos, sylls)
            if placed:
                break
        if placed is None:
            for l2 in (li, li + 1):
                if l2 >= len(lines):
                    break
                p0 = pos if l2 == li else 0
                for p2 in range(p0 + 1, min(len(lines[l2]), p0 + resync_window)):
                    placed = next((r for r in (_place(lines, l2, p2, c) for c in candidates) if r), None)
                    if placed:
                        stats["vncorenlp_resync"] += 1
                        break
                if placed:
                    break
        if placed is None:
            stats["vncorenlp_token_unaligned"] += 1
            if stats["vncorenlp_token_unaligned"] <= 5:
                print(f"  [không căn được] {tok!r} tại: {lines[li][pos:pos + 60]!r}" if li < len(lines) else tok)
            continue
        spans, li, pos = placed
        if any(lines[l][s:e] != syl for l, s, e, syl in spans):
            stats["syllables_normalized_by_vncorenlp"] += 1
        # một từ không được vắt qua hai dòng
        cur_line, cur = spans[0][0], []
        for (l, s, e, syl) in spans:
            if l != cur_line:
                words_per_line[cur_line].append(cur)
                cur_line, cur = l, []
            cur.append((s, e, syl))
        words_per_line[cur_line].append(cur)
    return words_per_line


def split_inner_punct(words, stats):
    """Tách "Việt_Nam-Thái_Lan" -> "Việt_Nam", "-", "Thái_Lan"; "X." -> "X", "."; dấu câu thành từ riêng."""
    out = []
    for w in words:
        cur = []
        for s, e, surf in w:
            if len(surf) != e - s:  # VnCoreNLP đã đổi dạng chữ -> không có dấu câu để tách
                cur.append((s, e, surf))
                continue
            cuts = [m.span() for m in INNER_HYPHEN_RE.finditer(surf)]
            m = None if surf in ABBREVIATIONS_KEEP else TRAILING_PUNCT_RE.search(surf)
            if m:
                cuts.append(m.span())
            if not cuts:
                cur.append((s, e, surf))
                continue
            stats["syllables_split_at_inner_punct"] += 1
            pos = 0
            for a, b in cuts:
                if a > pos:
                    cur.append((s + pos, s + a, surf[pos:a]))
                if cur:
                    out.append(cur)
                out.append([(s + a, s + b, surf[a:b])])
                cur, pos = [], b
            if pos < len(surf):
                cur.append((s + pos, e, surf[pos:]))
        if cur:
            out.append(cur)
    return out


def fill_gaps(line, words, stats):
    """Ký tự không phải khoảng trắng mà VnCoreNLP bỏ sót -> thêm thành từ một âm tiết."""
    covered = [False] * len(line)
    for w in words:
        for s, e, _ in w:
            for i in range(s, e):
                covered[i] = True
    extra = []
    for m in FALLBACK_TOKEN_RE.finditer(line):
        if not any(covered[m.start():m.end()]):
            extra.append([(m.start(), m.end(), m.group())])
        elif not all(covered[m.start():m.end()]):
            for i in range(m.start(), m.end()):
                if not covered[i]:
                    extra.append([(i, i + 1, line[i])])
    if extra:
        stats["gap_units_filled"] += len(extra)
    return sorted(words + extra, key=lambda w: w[0][0])


# ------------------------------------------------------------------------------
# 2. CẮT THEO RANH GIỚI THỰC THỂ + BIO
# ------------------------------------------------------------------------------
def split_at_boundaries(words, boundaries, text, stats):
    """Cắt âm tiết chứa ranh giới thực thể ở giữa, rồi cắt từ có ranh giới nằm giữa hai âm tiết."""
    out = []
    for w in words:
        sylls = []
        for s, e, surf in w:
            cuts = sorted(b for b in boundaries if s < b < e)
            if not cuts:
                sylls.append((s, e, surf))
                continue
            stats["syllables_split_at_entity_boundary"] += 1
            for a, b in zip([s] + cuts, cuts + [e]):
                sylls.append((a, b, text[a:b]))
        cur = [sylls[0]]
        for prev, syl in zip(sylls, sylls[1:]):
            if syl[0] in boundaries or prev[1] in boundaries:
                stats["words_split_at_entity_boundary"] += 1
                out.append(cur)
                cur = []
            cur.append(syl)
        out.append(cur)
    return out


def bio_tags(units, entities):
    """units: danh sách (start, end) tăng dần; entities đã sắp xếp, không chồng lấn.

    Đơn vị đầu tiên CHẠM vào thực thể -> B-, các đơn vị sau chạm cùng thực thể -> I-.
    Khi ranh giới đơn vị trùng ranh giới thực thể, BIO khôi phục đúng span; khi không trùng
    (val/test, đơn vị do tokenizer quyết định) span khôi phục sẽ lệch -> tính là thực thể không khôi phục được."""
    tags, ei, prev = [], 0, None
    for s, e in units:
        while ei < len(entities) and entities[ei]["end_char"] <= s:
            ei += 1
        if ei < len(entities) and entities[ei]["start_char"] < e:
            tags.append(("I-" if prev == ei else "B-") + entities[ei]["label"])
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


def build_article(rec, words_by_line, line_offsets, split, stats):
    text = rec["full_text"]
    entities = sorted(({k: e[k] for k in ("text", "label", "start_char", "end_char")} for e in rec["entities"]),
                      key=lambda e: e["start_char"])
    for a, b in zip(entities, entities[1:]):
        assert a["end_char"] <= b["start_char"], f"{rec['article_id']}: thực thể chồng lấn"
    boundaries = {e["start_char"] for e in entities} | {e["end_char"] for e in entities}

    words = []
    for off, line_words in zip(line_offsets, words_by_line):
        words.extend([[(off + s, off + e, surf) for s, e, surf in w] for w in line_words])
    if split == "train":
        # chỉ train được cắt theo nhãn gold; val/test giữ nguyên VnCoreNLP như lúc suy luận thật
        words = split_at_boundaries(words, boundaries, text, stats)

    units = [(m.start(), m.end()) for m in UNIT_RE.finditer(text)]
    word_offsets = [(w[0][0], w[-1][1]) for w in words]
    unit_tags = bio_tags(units, entities)
    word_tags = bio_tags(word_offsets, entities)

    gold = {(e["start_char"], e["end_char"], e["label"]) for e in entities}
    stats[f"{split}_entities"] += len(gold)
    for name, us, tags in (("unit", units, unit_tags), ("word", word_offsets, word_tags)):
        stats[f"{split}_{name}_entities_unrecoverable"] += len(gold - set(spans_from_bio(us, tags)))

    return {
        "article_id": rec["article_id"],
        "source": rec["source"],
        "category": rec["standardized_category"],
        "published_at": rec["published_at"],
        "url": rec["url"],
        "full_text": text,
        "entities": entities,
        # BamiBERT: âm tiết/dấu câu tách bằng UNIT_RE (tái lập được lúc suy luận);
        # khi tokenize, đơn vị có khoảng trắng đứng trước được thêm " " để giữ token "Ġ..."
        "units": [text[s:e] for s, e in units],
        "unit_offsets": [list(x) for x in units],
        "unit_tags": unit_tags,
        # dạng VnCoreNLP (đúng phân phối PhoBERT lúc pretrain); offset vẫn trỏ về văn bản gốc
        "words": ["_".join(surf for _, _, surf in w) for w in words],
        "word_offsets": [list(x) for x in word_offsets],
        "word_tags": word_tags,
    }


# ------------------------------------------------------------------------------
# 3. CHIA THEO THỜI GIAN
# ------------------------------------------------------------------------------
def parse_time(s):
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def temporal_split(articles):
    ordered = sorted(articles, key=lambda a: (parse_time(a["published_at"]), a["article_id"]))
    n, splits, start = len(ordered), {}, 0
    for i, (name, ratio) in enumerate(SPLIT_RATIOS):
        end = n if i == len(SPLIT_RATIOS) - 1 else start + round(n * ratio)
        splits[name] = ordered[start:end]
        start = end
    return splits


def describe(items):
    labels = Counter(e["label"] for a in items for e in a["entities"])
    times = [a["published_at"] for a in items]
    return {
        "articles": len(items),
        "entities": sum(labels.values()),
        "published_from": min(times),
        "published_to": max(times),
        "labels": dict(labels.most_common()),
        "sources": dict(Counter(a["source"] for a in items).most_common()),
        "categories": dict(Counter(a["category"] for a in items).most_common()),
        "units_max": max(len(a["units"]) for a in items),
        "words_max": max(len(a["words"]) for a in items),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", type=int, default=0, help="chỉ xử lý N bài đầu (chạy thử)")
    ap.add_argument("--gold", default=str(GOLD_FILE), help="file gold đầu vào (mặc định ner_gold_v2)")
    args = ap.parse_args()

    gold_file = Path(args.gold).resolve()
    recs = [json.loads(l) for l in gold_file.open(encoding="utf-8")]
    if args.test:
        recs = recs[:args.test]
    print(f"Đọc {len(recs)} bài từ {gold_file.relative_to(ROOT)}")

    # mỗi dòng không rỗng của mỗi bài là một dòng đầu vào VnCoreNLP
    all_lines, per_article = [], []
    for rec in recs:
        offs, pos = [], 0
        for line in rec["full_text"].split("\n"):
            if line.strip():
                offs.append(pos)
                all_lines.append(line)
            pos += len(line) + 1
        per_article.append(offs)

    print(f"Tách từ {len(all_lines)} dòng bằng VnCoreNLP...")
    tokens = run_vncorenlp(all_lines)
    stats = Counter()
    words_by_line = align_tokens(all_lines, tokens, stats)
    words_by_line = [fill_gaps(l, split_inner_punct(w, stats), stats) for l, w in zip(all_lines, words_by_line)]

    split_of = {r["article_id"]: name for name, items in temporal_split(recs).items() for r in items}
    splits, li = {name: [] for name, _ in SPLIT_RATIOS}, 0
    for rec, offs in zip(recs, per_article):
        name = split_of[rec["article_id"]]
        splits[name].append(build_article(rec, words_by_line[li:li + len(offs)], offs, name, stats))
        li += len(offs)
    for items in splits.values():
        items.sort(key=lambda a: (parse_time(a["published_at"]), a["article_id"]))
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for name, items in splits.items():
        with (OUT_DIR / f"{name}.jsonl").open("w", encoding="utf-8") as f:
            for a in items:
                f.write(json.dumps(a, ensure_ascii=False) + "\n")

    report = {
        "input": str(gold_file.relative_to(ROOT)),
        "bio_labels": BIO_LABELS,
        "split_rule": "sắp xếp theo published_at tăng dần (hòa -> article_id); 80/10/10",
        "vncorenlp_tokens": len(tokens),
        "alignment": dict(stats),
        "splits": {name: describe(items) for name, items in splits.items()},
    }
    (OUT_DIR / "split_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"alignment": report["alignment"],
                      **{k: {x: v[x] for x in ("articles", "entities", "published_from", "published_to")}
                         for k, v in report["splits"].items()}}, ensure_ascii=False, indent=2))
    print(f"Ghi {OUT_DIR.relative_to(ROOT)}/{{train,val,test}}.jsonl + split_report.json")


if __name__ == "__main__":
    main()
