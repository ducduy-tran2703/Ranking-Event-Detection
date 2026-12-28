"""
================================================================================
THƯ VIỆN DÙNG CHUNG CHO PIPELINE GÁN NHÃN NER v2
================================================================================
Chức năng:
1. Dựng prompt gán nhãn từ docs/NER_GUIDELINE.md (mục 0-7) + few-shot.
2. Chia bài báo thành các đoạn ~180 từ (giữ offset gốc).
3. Parse output dạng thẻ nội dòng <LABEL>...</LABEL> và căn về offset trên văn bản gốc
   theo TỪNG LẦN XUẤT HIỆN (không còn "tìm chuỗi rồi áp cho cả bài" như v0).
4. So khớp kết quả 2 model -> cụm bất đồng -> prompt cho model trọng tài.
5. Luật hậu xử lý theo guideline (blacklist, span > 16 âm tiết, DOC không số hiệu, bảng phân xử).
6. Chuẩn hóa chuyên mục.

Tự kiểm tra (không cần GPU):  python src/ner_common.py --selftest
================================================================================
"""

import re
import sys
import json
import unicodedata
from pathlib import Path
from collections import Counter

VALID_LABELS = ("PER", "ORG", "LOC", "EVENT", "DOC", "PRODUCT")
# Đường dẫn tuyệt đối theo vị trí file -> chạy script từ thư mục nào cũng được
ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
SAMPLE_FILE = DATA_DIR / "sample" / "ner_sample_4000.jsonl"
V1_DIR = DATA_DIR / "labeling_v1"
V2_DIR = DATA_DIR / "labeling_v2"
GUIDELINE_FILE = ROOT / "docs" / "NER_GUIDELINE.md"

# ------------------------------------------------------------------------------
# 1. CHUẨN HÓA
# ------------------------------------------------------------------------------
STANDARD_CATEGORY_MAP = {
    "Y Tế": "Sức Khỏe",
    "Quốc Tế": "Thế Giới",
    "Khoa học - Công Nghệ": "Khoa học - Công nghệ",
}


def normalize_nfc(s):
    return unicodedata.normalize("NFC", s or "")


def standardize_category(cat):
    cat = normalize_nfc(cat).strip()
    return STANDARD_CATEGORY_MAP.get(cat, cat)


def build_full_text(item):
    """Giữ đúng template v0 để offset và phân phối đầu vào không đổi."""
    title = (item.get("title") or "").strip()
    sapo = (item.get("sapo") or "").strip()
    content = (item.get("content_text") or "").strip()
    parts = []
    if title:
        parts.append(f"Tiêu đề: {title}")
    if sapo:
        parts.append(f"Sapo: {sapo}")
    if content:
        parts.append(f"Nội dung:\n{content}")
    return normalize_nfc("\n\n".join(parts))


# ------------------------------------------------------------------------------
# 2. PROMPT
# ------------------------------------------------------------------------------
def load_guideline_rules():
    """Lấy mục 0-7 của guideline (bỏ mục 8 - phần QC không liên quan tới model)."""
    text = GUIDELINE_FILE.read_text(encoding="utf-8")
    cut = text.find("## 8.")
    return text[:cut].strip() if cut != -1 else text.strip()


TAG_INSTRUCTIONS = """
---
# CÁCH TRẢ LỜI (BẮT BUỘC)

Bạn nhận một ĐOẠN của bài báo (kèm tiêu đề bài để hiểu ngữ cảnh).
- Chép lại NGUYÊN VĂN đoạn văn, chỉ chèn thẻ quanh mỗi thực thể: <PER>...</PER>, <ORG>...</ORG>, <LOC>...</LOC>, <EVENT>...</EVENT>, <DOC>...</DOC>, <PRODUCT>...</PRODUCT>.
- Gán MỌI lần xuất hiện, kể cả thực thể lặp lại nhiều lần.
- Không lồng thẻ. Không sửa, thêm, bớt, dịch hay tóm tắt bất kỳ chữ nào ngoài việc chèn thẻ.
- Chỉ in ra đoạn văn đã gắn thẻ, không giải thích, không dùng markdown.
"""

FEWSHOT_USER = """Tiêu đề bài: Hải Phòng thắng đậm ở V-League
Đoạn cần gắn thẻ:
Chiều 12/9, tại sân Lạch Tray (TP Hải Phòng), Hải Phòng thắng 3-0. HLV Chu Đình Nghiêm cho biết Chủ tịch UBND TP Hải Phòng đã thưởng nóng. Bộ trưởng Bộ Văn hóa, Thể thao và Du lịch Nguyễn Văn Hùng dự khán cùng đại diện VPF. Trận đấu được phát trên FPT Play và YouTube. Theo Nghị định 100/2019/NĐ-CP, các đội phải công khai tài chính. Ông cho rằng AI và sách giáo khoa không liên quan, còn giá vé chỉ 50.000 đồng."""

FEWSHOT_ASSISTANT = """Chiều 12/9, tại <LOC>sân Lạch Tray</LOC> (<LOC>TP Hải Phòng</LOC>), <ORG>Hải Phòng</ORG> thắng 3-0. HLV <PER>Chu Đình Nghiêm</PER> cho biết Chủ tịch <ORG>UBND TP Hải Phòng</ORG> đã thưởng nóng. Bộ trưởng <ORG>Bộ Văn hóa, Thể thao và Du lịch</ORG> <PER>Nguyễn Văn Hùng</PER> dự khán cùng đại diện <ORG>VPF</ORG>. Trận đấu được phát trên <PRODUCT>FPT Play</PRODUCT> và <PRODUCT>YouTube</PRODUCT>. Theo <DOC>Nghị định 100/2019/NĐ-CP</DOC>, các đội phải công khai tài chính. Ông cho rằng AI và sách giáo khoa không liên quan, còn giá vé chỉ 50.000 đồng."""


def build_system_prompt():
    return (
        "Bạn là chuyên gia gán nhãn thực thể có tên (NER) cho báo chí tiếng Việt. "
        "Tuân thủ TUYỆT ĐỐI bộ hướng dẫn dưới đây.\n\n"
        + load_guideline_rules()
        + "\n"
        + TAG_INSTRUCTIONS
    )


def build_tag_messages(system_prompt, title, chunk_text):
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": FEWSHOT_USER},
        {"role": "assistant", "content": FEWSHOT_ASSISTANT},
        {"role": "user", "content": f"Tiêu đề bài: {title}\nĐoạn cần gắn thẻ:\n{chunk_text}"},
    ]


# ------------------------------------------------------------------------------
# 3. CHIA ĐOẠN
# ------------------------------------------------------------------------------
SENT_SPLIT = re.compile(r"(?<=[.!?…])\s+(?=[A-ZĐÀ-Ỹ\"“(])")


def _pieces(full_text, max_words):
    """Tách theo đoạn văn; đoạn quá dài thì tách tiếp theo câu. Trả về (start, end)."""
    for m in re.finditer(r"[^\n]+", full_text):
        s, e = m.start(), m.end()
        para = full_text[s:e]
        if len(para.split()) <= max_words:
            yield s, e
            continue
        cur = s
        for sm in SENT_SPLIT.finditer(para):
            cut = s + sm.start()
            if len(full_text[cur:cut].split()) >= max_words // 2:
                yield cur, cut
                cur = s + sm.end()
        yield cur, e


def chunk_article(full_text, target_words=180, max_words=260):
    """Gộp các mảnh liên tiếp tới ~target_words. Trả về list (start, end) trên full_text."""
    chunks, cur_s, cur_e, cur_w = [], None, None, 0
    for s, e in _pieces(full_text, max_words):
        w = len(full_text[s:e].split())
        if cur_s is not None and cur_w + w > target_words:
            chunks.append((cur_s, cur_e))
            cur_s, cur_w = None, 0
        if cur_s is None:
            cur_s = s
        cur_e, cur_w = e, cur_w + w
    if cur_s is not None:
        chunks.append((cur_s, cur_e))
    return chunks


# ------------------------------------------------------------------------------
# 4. PARSE THẺ NỘI DÒNG & CĂN OFFSET
# ------------------------------------------------------------------------------
TAG_RE = re.compile(r"<(PER|ORG|LOC|EVENT|DOC|PRODUCT)>(.*?)</\1>", re.DOTALL)
ANY_TAG_RE = re.compile(r"</?(?:PER|ORG|LOC|EVENT|DOC|PRODUCT)>")


def _is_boundary(text, s, e):
    before = text[s - 1] if s > 0 else " "
    after = text[e] if e < len(text) else " "
    return not before.isalnum() and not after.isalnum()


def _find_bounded(text, needle, start):
    while True:
        p = text.find(needle, start)
        if p == -1 or _is_boundary(text, p, p + len(needle)):
            return p
        start = p + 1


def parse_tagged_output(raw, chunk_text, chunk_offset):
    """
    Căn từng thẻ về vị trí trong chunk_text bằng con trỏ tiến dần (monotonic), nên
    hai lần xuất hiện của cùng một chuỗi được gán theo đúng ngữ cảnh của từng lần.
    Trả về (entities, stats).
    """
    raw = normalize_nfc(raw or "").strip()
    raw = re.sub(r"^```[a-zA-Z]*\n?|```$", "", raw).strip()
    ents, unaligned, cursor = [], 0, 0
    for m in TAG_RE.finditer(raw):
        label, ent_text = m.group(1), m.group(2).strip()
        ent_text = ANY_TAG_RE.sub("", ent_text).strip()
        if not ent_text:
            continue
        p = _find_bounded(chunk_text, ent_text, cursor)
        if p == -1:
            unaligned += 1
            continue
        ents.append({
            "text": ent_text,
            "label": label,
            "start_char": chunk_offset + p,
            "end_char": chunk_offset + p + len(ent_text),
        })
        cursor = p + len(ent_text)

    plain = ANY_TAG_RE.sub("", raw)
    fidelity = _copy_fidelity(plain, chunk_text)
    return ents, {"n_tags": len(ents) + unaligned, "unaligned": unaligned, "fidelity": fidelity}


def _copy_fidelity(plain, original):
    a, b = " ".join(plain.split()), " ".join(original.split())
    if a == b:
        return 1.0
    import difflib
    return round(difflib.SequenceMatcher(None, a, b, autojunk=False).ratio(), 4)


# ------------------------------------------------------------------------------
# 5. SO KHỚP 2 MODEL & PROMPT TRỌNG TÀI
# ------------------------------------------------------------------------------
def span_key(e):
    return (e["start_char"], e["end_char"], e["label"])


def diff_annotations(ents_a, ents_b):
    """
    Trả về (agreed, disputes).
    - agreed: span trùng khớp hoàn toàn (vị trí + nhãn) giữa 2 model.
    - disputes: list cụm {start, end, a: [...], b: [...]}, mỗi cụm là vùng chồng lấn
      mà 2 model gán khác nhau (khác nhãn, khác biên, hoặc chỉ 1 model gán).
    """
    keys_a = {span_key(e): e for e in ents_a}
    keys_b = {span_key(e): e for e in ents_b}
    common = set(keys_a) & set(keys_b)
    agreed = [keys_a[k] for k in sorted(common)]

    rest = [("a", e) for k, e in keys_a.items() if k not in common] + \
           [("b", e) for k, e in keys_b.items() if k not in common]
    rest.sort(key=lambda x: (x[1]["start_char"], x[1]["end_char"]))

    clusters = []
    for side, e in rest:
        if clusters and e["start_char"] < clusters[-1]["end"]:
            c = clusters[-1]
            c["end"] = max(c["end"], e["end_char"])
        else:
            c = {"start": e["start_char"], "end": e["end_char"], "a": [], "b": []}
            clusters.append(c)
        c[side].append(e)

    # Một span "đã đồng thuận" nằm trong cụm bất đồng thì phải được đưa vào cả 2 phương án
    # để trọng tài thấy bức tranh đầy đủ; đồng thời loại khỏi agreed để không bị trùng.
    agreed_out = []
    for e in agreed:
        host = next((c for c in clusters if e["start_char"] < c["end"] and c["start"] < e["end_char"]), None)
        if host:
            host["a"].append(e)
            host["b"].append(e)
        else:
            agreed_out.append(e)
    for c in clusters:
        c["a"].sort(key=lambda e: e["start_char"])
        c["b"].sort(key=lambda e: e["start_char"])
    return agreed_out, clusters


def preprocess_votes(full_text, ents):
    """
    Áp bóc danh xưng + luật guideline cho output của TỪNG model trước khi so khớp:
    các bất đồng vốn sẽ bị luật loại bỏ ("Chính phủ" vs không gán...) không phải hỏi trọng tài
    (đo trên 100 bài test: giảm 19% số cụm bất đồng).
    """
    from clean_dataset import clean_spans_for_article  # import muộn: clean_dataset import ngược ner_common
    cleaned, _ = clean_spans_for_article(full_text, ents)
    kept, _ = apply_guideline_rules(cleaned)
    return kept


def dispute_signature(disputes):
    """Dấu vân tay danh sách cụm bất đồng, để quyết định trọng tài chỉ được dùng khi khớp đúng danh sách."""
    import hashlib
    raw = json.dumps([(d["start"], d["end"]) for d in disputes])
    return hashlib.md5(raw.encode()).hexdigest()[:16]


def _context_window(full_text, start, end, radius=220):
    s = max(0, start - radius)
    e = min(len(full_text), end + radius)
    while s > 0 and not full_text[s - 1].isspace():
        s -= 1
    while e < len(full_text) and not full_text[e].isspace():
        e += 1
    return s, e


def _render(full_text, s, e, ents):
    out, cur = [], s
    for x in ents:
        out.append(full_text[cur:x["start_char"]])
        out.append(f"<{x['label']}>{full_text[x['start_char']:x['end_char']]}</{x['label']}>")
        cur = x["end_char"]
    out.append(full_text[cur:e])
    return "".join(out).replace("\n", " ")


def build_judge_messages(system_prompt, full_text, cluster, seed=""):
    """
    Trọng tài chọn A / B / C. Thứ tự phương án của 2 model được XÁO ngẫu nhiên (cố định theo seed)
    để khử thiên vị vị trí; "không gán" (nếu có) luôn đứng cuối.
    Trả về (messages, mapping) với mapping: chữ cái -> nguồn ("a" | "b" | "none").
    """
    import hashlib
    import random
    s, e = _context_window(full_text, cluster["start"], cluster["end"])
    focus = full_text[cluster["start"]:cluster["end"]].replace("\n", " ")
    sources = ["a", "b"]
    random.Random(int(hashlib.md5(f"{seed}:{cluster['start']}:{cluster['end']}".encode()).hexdigest(), 16)).shuffle(sources)
    if cluster["a"] and cluster["b"]:
        sources.append("none")
    mapping = {letter: src for letter, src in zip("ABC", sources)}
    lines = [f"Cụm từ đang tranh chấp: «{focus}»", ""]
    for letter, src in mapping.items():
        ents = [] if src == "none" else cluster[src]
        desc = "không gán thực thể nào cho cụm này" if not ents else _render(full_text, s, e, ents)
        lines.append(f"Phương án {letter}: {desc}")
    letters = "/".join(mapping)
    user = (
        "Hai người gán nhãn bất đồng ở cụm từ dưới đây. Dựa trên hướng dẫn, chọn phương án ĐÚNG NHẤT.\n\n"
        + "\n".join(lines)
        + f"\n\nChỉ trả lời đúng một chữ cái: {letters}."
    )
    system = system_prompt.split("---\n# CÁCH TRẢ LỜI")[0].strip()
    return [{"role": "system", "content": system}, {"role": "user", "content": user}], mapping


def parse_judge_answer(raw, allowed):
    m = re.search(r"\b([ABC])\b", (raw or "").strip().upper())
    return m.group(1) if m and m.group(1) in allowed else None


# ------------------------------------------------------------------------------
# 6. LUẬT HẬU XỬ LÝ THEO GUIDELINE
# ------------------------------------------------------------------------------
# Đếm theo âm tiết tiếng Việt: tên tổ chức hợp lệ thường 11-14 âm tiết
# ("Bệnh viện Đại học Y Dược Thành phố Hồ Chí Minh" = 11), nên 10 là quá chặt.
MAX_SPAN_WORDS = 16

# Không bao giờ là thực thể (mục 1-6 "Không gán"), so sánh sau khi lower()
STOPLIST = {
    # danh từ chung / khái niệm
    "ai", "trí tuệ nhân tạo", "uav", "drone", "5g", "4g", "2g", "6g", "mạng xã hội", "sách giáo khoa",
    "chung cư", "bhyt", "bhxh", "usd", "vnd", "đồng", "euro", "lương cơ sở", "pháp luật",
    "bệnh viện", "ngân hàng", "doanh nghiệp", "nhà trường", "trường", "trường đại học", "công ty",
    "đội tuyển", "tuyển quốc gia", "đội tuyển quốc gia", "đội", "tuyển", "thành phố", "tỉnh", "nước",
    "nhà nước", "đảng", "trung ương", "ubnd", "hđnd", "sở", "bộ", "chính quyền", "địa phương",
    "khu vực", "vùng cao", "hè", "thí sinh", "học sinh", "sinh viên", "cán bộ", "công chức",
    "viên chức", "sĩ quan", "cựu chiến binh", "chó", "mèo", "bão", "áp thấp nhiệt đới",
    "lễ tốt nghiệp", "lễ khai mạc", "lễ bế mạc", "hội thảo", "cuộc họp", "phiên họp", "hội nghị",
    "thông tư", "nghị định", "nghị quyết", "luật", "quyết định", "kế hoạch", "đề án", "chỉ thị",
    "tiêu đề", "sapo", "nội dung",
    # chức danh đứng một mình
    "tổng bí thư, chủ tịch nước", "tổng bí thư", "chủ tịch nước", "thủ tướng", "thủ tướng chính phủ",
    "chủ tịch quốc hội", "phó thủ tướng", "bộ trưởng",
}

STOP_PATTERNS = [
    re.compile(r"^(bệnh|hội chứng|virus|vi rút|ung thư|sốt|cúm)\b", re.I),
    re.compile(r"^(năm học|lớp)\s+\d", re.I),
    re.compile(r"^[\d.,\s]+(tỷ|triệu|nghìn|ngàn)?\s*(đồng|usd|vnd|euro)$", re.I),
    re.compile(r"^(https?://|www\.)|\.(com|vn|net|org)(/|$)", re.I),
]

DOC_NAMED_RE = re.compile(
    r"^(Luật|Bộ luật|Hiến pháp|Hiệp định|Công ước|Điều lệ|Hiệp ước|Nghị định thư|Tuyên bố|Hiến chương)\s+\S", re.U
)

# Mục 7 - bảng phân xử cho các chuỗi không phụ thuộc ngữ cảnh
FORCED_LABELS = {
    "VN-Index": "PRODUCT", "HNX-Index": "PRODUCT", "UPCoM-Index": "PRODUCT", "HNX30": "PRODUCT",
    "VN30": "PRODUCT", "S&P 500": "PRODUCT", "Dow Jones": "PRODUCT", "Nasdaq": "PRODUCT",
    "YouTube": "PRODUCT", "X": "PRODUCT", "Weibo": "PRODUCT", "Truth Social": "PRODUCT",
    "Facebook": "PRODUCT", "TikTok": "PRODUCT", "Zalo": "PRODUCT", "Instagram": "PRODUCT",
    "ChatGPT": "PRODUCT", "VNeID": "PRODUCT", "IELTS": "PRODUCT",
    "USS Abraham Lincoln": "PRODUCT", "The Odyssey": "PRODUCT",
}
FORCED_PATTERNS = [
    (re.compile(r"^Giải thưởng\s"), "EVENT"),
    (re.compile(r"^Quốc hội khóa\s"), "ORG"),
]


def _forced_label(text):
    if text in FORCED_LABELS:
        return FORCED_LABELS[text]
    for rx, lab in FORCED_PATTERNS:
        if rx.search(text):
            return lab
    return None


# Tên riêng viết thường hợp lệ (thương hiệu) - ngoại lệ cho drop_common_nouns
LOWERCASE_NAME_WHITELIST = {"adidas", "vivo", "facebook", "zalo", "motorola", "razr fold", "dnata", "itechwx"}


def drop_common_nouns(entities):
    """
    Lọc cuối: span không có chữ hoa và không có chữ số thì gần như chắc chắn là danh từ chung
    ("sân bay", "công an", "kỳ thi", "cơ quan thuế"...), vì tên riêng tiếng Việt luôn viết hoa.
    Dùng str.isupper() thay vì regex [A-ZÀ-Ỹ]: khoảng À-Ỹ chứa cả chữ thường có dấu (â, ơ...).
    CHỈ gọi ở bước cuối build_gold_v2, KHÔNG đưa vào preprocess_votes (sẽ làm đổi danh sách cụm bất đồng
    -> lệch chữ ký -> mất quyết định trọng tài đã chạy).
    """
    kept = [e for e in entities
            if any(ch.isupper() or ch.isdigit() for ch in e["text"]) or e["text"].lower() in LOWERCASE_NAME_WHITELIST]
    return kept, len(entities) - len(kept)


# ------------------------------------------------------------------------------
# 6b. LUẬT SAU PHẢN BIỆN ĐỘC LẬP (chỉ dùng ở bước cuối build_gold_v2)
# ------------------------------------------------------------------------------
# Tất cả luật dưới đây KHÔNG được đưa vào preprocess_votes: đổi chúng sẽ đổi danh sách cụm bất đồng
# -> lệch chữ ký -> mất quyết định trọng tài đã chạy.

# Tên chung đứng một mình (so khớp CẢ span, nên "CLB Hải Phòng", "Viện Pasteur" vẫn giữ)
FINAL_STOPLIST = {"clb", "công an", "quân đội", "viện", "tập đoàn", "trung tâm", "diễn đàn", "đại hội"}

# Hoán dụ cố định: trong tin tức gần như luôn chỉ bộ máy chính quyền; tạp chí khoa học xếp cùng cơ quan báo chí
FINAL_FORCED_LABELS = {"Nhà Trắng": "ORG", "Lầu Năm Góc": "ORG", "Điện Kremlin": "ORG", "Zootaxa": "ORG"}

# Cơ quan không mơ hồ: gán ORG kể cả khi nằm trong chức danh ("Thủ tướng Chính phủ" -> ORG "Chính phủ"), theo G6
TITLE_INSTITUTIONS = ["Ủy ban Thường vụ Quốc hội", "Ban Chấp hành Trung ương", "Mặt trận Tổ quốc Việt Nam",
                      "Văn phòng Chính phủ", "Văn phòng Quốc hội", "Bộ Chính trị", "Ban Bí thư",
                      "Chính phủ", "Quốc hội"]

# Sửa tay các ca lẻ không đáng viết luật: (article_id, start_char) cần bỏ
MANUAL_DROPS = {
    ("7c964b5b5e", 2757),  # "Anh là đội trưởng đội tuyển quốc gia Anh..." - đại từ, bị gán LOC
}

PER_INITIALS_RE = re.compile(r"^[A-ZĐ]\.?$")  # một chữ cái ("T.", "H."); giữ "N.V.T." (viết tắt cả họ tên), "MONO"
ABBR_IN_PARENS_RE = re.compile(r"^(.*\S)\s*\(([A-ZĐ][A-ZĐ0-9&.\-]{1,14})\)$")  # "Tổng cục X (KTO)"
TOKEN_RE = re.compile(r"\w+|[^\w\s]")
SENTENCE_END = set(".!?:…\n")
OPENERS = set("\"'“‘(«[ ")


def is_sentence_initial(text, pos):
    """Vị trí pos là đầu câu/đầu dòng (bỏ qua khoảng trắng và dấu mở ngoặc/nháy phía trước)."""
    i = pos - 1
    while i >= 0 and text[i] in OPENERS:
        i -= 1
    return i < 0 or text[i] in SENTENCE_END


def capitalized_neighbor(text, s, e, covered=()):
    """Từ liền trước (không phải đầu câu) hoặc liền sau span viết hoa và KHÔNG thuộc thực thể nào khác
    -> span nằm giữa một tên dài hơn ("Đảng nước Nga Thống nhất": "Nga" có "Thống" liền sau).
    Từ bên cạnh thuộc thực thể khác ("Thủ tướng Nhật Bản Sanae Takaichi") thì không tính."""
    def in_entity(pos):
        return any(a <= pos < b for a, b in covered)

    def name_like(word):  # từ viết tắt viết hoa toàn bộ (UAV, RHDP) không coi là một phần của tên
        return word[0].isupper() and not (len(word) >= 2 and word.isupper())
    after = re.match(r" (\w+)", text[e:e + 40])
    if after and name_like(after.group(1)) and not in_entity(e + 1):
        return True
    before = re.search(r"(\w+) $", text[max(0, s - 40):s])
    if before and name_like(before.group(1)):
        b_start = s - 1 - len(before.group(1))
        return not is_sentence_initial(text, b_start) and not in_entity(b_start)
    return False


# Từ tạo tên đứng trước: tên người ngay sau các từ này thường là một phần của địa danh/giải thưởng
# ("thành phố Hồ Chí Minh", "Huân chương Hồ Chí Minh", "đường Lê Lợi") -> không lan truyền PER vào đó
NAME_FORMING_HEADS = {"phố", "đường", "chương", "thưởng", "lăng", "trường", "cầu", "sân", "chợ", "cảng",
                      "đảo", "sông", "núi", "phường", "xã", "huyện", "tỉnh", "quận", "tượng", "viện", "đài"}


class CommonWordOracle:
    """
    Dựa trên kho 28.746 bài: span chỉ viết hoa chữ đầu ("Mật ong", "Hải sản") nằm ở đầu câu là danh từ chung
    nếu dạng viết thường phổ biến mà dạng viết hoa hầu như không xuất hiện GIỮA câu.
    Tên riêng như "Pháp" viết hoa giữa câu hàng nghìn lần -> giữ; tên có chữ hoa phía sau
    ("Thành phố Huế", "Tỉnh Gia Lai") -> không xét.
    """
    MIN_LOWER, MAX_MID_CAP_RATIO = 20, 0.05
    SENT_END_TOKENS = {".", "!", "?", ":", "…", '"', "“", "”", "'", "(", "-", "–"}

    def __init__(self, candidates, silver_dir):
        variants = {}
        for t in candidates:
            toks = tuple(TOKEN_RE.findall(t))
            if 1 <= len(toks) <= 3 and toks[0][:1].isupper() and not any(ch.isupper() for ch in t[1:]):
                low = (toks[0][:1].lower() + toks[0][1:],) + toks[1:]
                variants[t] = (toks, low)
        caps = {v[0]: t for t, v in variants.items()}
        lows = {v[1] for v in variants.values()}
        mid_cap, low_count = Counter(), Counter()
        for fp in sorted(Path(silver_dir).glob("*.jsonl")):
            with open(fp, encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    a = json.loads(line)
                    toks = TOKEN_RE.findall(normalize_nfc(" . ".join(
                        str(a.get(k) or "") for k in ("title", "sapo", "content_text"))))
                    for n in (1, 2, 3):
                        for i in range(len(toks) - n + 1):
                            g = tuple(toks[i:i + n])
                            if g in lows:
                                low_count[g] += 1
                            elif g in caps and i > 0 and toks[i - 1] not in self.SENT_END_TOKENS:
                                mid_cap[g] += 1
        self.stats = {t: (mid_cap[cap], low_count[low]) for t, (cap, low) in variants.items()}

    def lower_dominant(self, text):
        """Dạng viết thường phổ biến hơn dạng viết hoa giữa câu ("anh" đại từ so với "Anh" nước Anh/tên).
        Chỉ dùng để CHẶN LAN TRUYỀN vào vị trí đầu câu, không dùng để loại nhãn có sẵn."""
        if text not in self.stats:
            return False
        mid, low = self.stats[text]
        return low >= self.MIN_LOWER and low > mid

    def is_common(self, text):
        if text not in self.stats:
            return False  # có chữ hoa phía sau hoặc dài > 3 token -> coi là tên riêng
        mid, low = self.stats[text]
        return low >= self.MIN_LOWER and mid <= self.MAX_MID_CAP_RATIO * low


def final_filters(article_id, full_text, entities, oracle, stats):
    """Lọc/chỉnh span sau phản biện (trước bước lan truyền). Trả về list mới."""
    out = []
    for e in entities:
        t, s = e["text"], e["start_char"]
        if e["label"] == "PER" and PER_INITIALS_RE.match(t):
            stats["final_per_initials_dropped"] += 1
            continue
        if t.lower() in FINAL_STOPLIST:
            stats["final_generic_head_dropped"] += 1
            continue
        if (article_id[:10], s) in MANUAL_DROPS:
            stats["final_manual_dropped"] += 1
            continue
        if e["label"] != "PER" and is_sentence_initial(full_text, s) and oracle.is_common(t):
            stats["final_sentence_initial_common_dropped"] += 1
            continue
        if t in FINAL_FORCED_LABELS and e["label"] != FINAL_FORCED_LABELS[t]:
            e = {**e, "label": FINAL_FORCED_LABELS[t]}
            stats["final_forced_relabel"] += 1
        if e["label"] == "LOC" and t in ("Trung", "Nam", "Bắc", "Tây") and full_text[s - 5:s] == "miền ":
            e = {**e, "text": "miền " + t, "start_char": s - 5}
            stats["final_region_extended"] += 1
        m = ABBR_IN_PARENS_RE.match(e["text"])
        if m:
            name, abbr = m.group(1), m.group(2)
            a_start = e["start_char"] + e["text"].rindex("(" + abbr + ")") + 1
            out.append({**e, "text": name, "end_char": e["start_char"] + len(name), "src": e.get("src", "") + "+split_abbr"})
            out.append({**e, "text": abbr, "start_char": a_start, "end_char": a_start + len(abbr), "src": e.get("src", "") + "+split_abbr"})
            stats["final_abbr_split"] += 1
            continue
        out.append(e)
    return sorted(out, key=lambda x: x["start_char"])


def add_org_in_title(full_text, entities, stats):
    """Gán ORG cho cơ quan không mơ hồ ở mọi chỗ còn trống (kể cả trong chức danh), theo guideline G6."""
    taken = [(e["start_char"], e["end_char"]) for e in entities]
    loc_starts = {e["start_char"] for e in entities if e["label"] == "LOC"}
    added = []
    for name in TITLE_INSTITUTIONS:  # tên dài trước -> "Văn phòng Chính phủ" được ưu tiên hơn "Chính phủ"
        p = _find_bounded(full_text, name, 0)
        while p != -1:
            q = p + len(name)
            # "Chính phủ Nhật Bản", "Quốc hội Hàn Quốc" (ngay sau là LOC): tên đầy đủ dài hơn, không tự đoán -> bỏ qua.
            # Tên người phía sau ("Thủ tướng Chính phủ Phạm Minh Chính") thì vẫn gán.
            if q + 1 not in loc_starts:
                if all(q <= a or b <= p for a, b in taken):
                    added.append({"text": name, "label": "ORG", "start_char": p, "end_char": q, "src": "rule_org_in_title"})
                    taken.append((p, q))
            p = _find_bounded(full_text, name, q)
    stats["final_org_in_title_added"] += len(added)
    return sorted(entities + added, key=lambda x: x["start_char"])


def apply_guideline_rules(entities):
    """Lọc/chỉnh nhãn theo guideline. Trả về (entities, stats)."""
    stats = {"too_long": 0, "stoplist": 0, "doc_no_id": 0, "per_lowercase": 0, "forced_relabel": 0}
    out = []
    for e in entities:
        t, lab = e["text"], e["label"]
        low = t.lower()
        if len(t.split()) > MAX_SPAN_WORDS:
            stats["too_long"] += 1
            continue
        if low in STOPLIST or any(rx.search(t) for rx in STOP_PATTERNS):
            stats["stoplist"] += 1
            continue
        forced = _forced_label(t)
        if forced and forced != lab:
            e = {**e, "label": forced}
            lab = forced
            stats["forced_relabel"] += 1
        if lab == "DOC" and not re.search(r"\d", t) and not DOC_NAMED_RE.search(t):
            stats["doc_no_id"] += 1
            continue
        if lab == "PER" and t[:1].islower():
            stats["per_lowercase"] += 1
            continue
        out.append(e)
    return out, stats


# ------------------------------------------------------------------------------
# 7. TỰ KIỂM TRA
# ------------------------------------------------------------------------------
def _selftest():
    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    text = build_full_text({
        "title": "Hải Phòng thắng Hà Nội",
        "sapo": "CLB Hải Phòng thắng tại Hải Phòng.",
        "content_text": "Hải Phòng thắng 2-0.\n\n" + " ".join(["Câu văn mẫu dài."] * 150) + "\n\nHà Nội thua.",
    })
    chunks = chunk_article(text)
    assert chunks[0][0] == 0 and chunks[-1][1] == len(text), chunks
    assert all(len(text[s:e].split()) <= 260 for s, e in chunks), [len(text[s:e].split()) for s, e in chunks]

    # cùng chuỗi "Hải Phòng" nhưng 2 nhãn khác nhau theo ngữ cảnh
    s0, e0 = chunks[0]
    ch = text[s0:e0]
    sapo_line = "Sapo: CLB Hải Phòng thắng tại Hải Phòng."
    raw = ch.replace(sapo_line, "Sapo: <ORG>CLB Hải Phòng</ORG> thắng tại <LOC>Hải Phòng</LOC>.")
    ents, st = parse_tagged_output(raw, ch, s0)
    got = [(text[e["start_char"]:e["end_char"]], e["label"]) for e in ents]
    assert got == [("CLB Hải Phòng", "ORG"), ("Hải Phòng", "LOC")], got
    assert st["fidelity"] == 1.0 and st["unaligned"] == 0, st
    # model tự thêm lời dẫn + thẻ bịa không có trong văn bản
    ents2, st2 = parse_tagged_output("Đây là kết quả:\n<PER>Nguyễn Văn Bịa</PER> " + raw, ch, s0)
    assert st2["unaligned"] == 1 and len(ents2) == 2, st2

    # so khớp 2 model
    A = [{"text": "UBND tỉnh Quảng Ninh", "label": "ORG", "start_char": 0, "end_char": 20},
         {"text": "Tô Lâm", "label": "PER", "start_char": 30, "end_char": 36}]
    B = [{"text": "Quảng Ninh", "label": "LOC", "start_char": 10, "end_char": 20},
         {"text": "Tô Lâm", "label": "PER", "start_char": 30, "end_char": 36},
         {"text": "Việt Nam", "label": "LOC", "start_char": 50, "end_char": 58}]
    agreed, disputes = diff_annotations(A, B)
    assert [e["text"] for e in agreed] == ["Tô Lâm"], agreed
    assert len(disputes) == 2 and not disputes[1]["a"] and disputes[1]["b"], disputes
    ft = "UBND tỉnh Quảng Ninh họp. Ông Tô Lâm đến. Tại đây, Việt Nam ký kết."
    msgs, mapping = build_judge_messages("SYS\n---\n# CÁCH TRẢ LỜI x", ft, disputes[0], seed="art1")
    assert sorted(mapping.values()) == ["a", "b", "none"] and mapping["C"] == "none", mapping
    assert "<ORG>UBND tỉnh Quảng Ninh</ORG>" in msgs[1]["content"]
    letter_a = next(k for k, v in mapping.items() if v == "a")
    line_a = next(l for l in msgs[1]["content"].splitlines() if l.startswith(f"Phương án {letter_a}:"))
    assert "<ORG>UBND tỉnh Quảng Ninh</ORG>" in line_a, line_a  # chữ cái trỏ đúng phương án của model A
    assert msgs[0]["content"] == "SYS"
    assert build_judge_messages("SYS", ft, disputes[0], seed="art1")[1] == mapping  # xáo cố định theo seed
    # trên nhiều cụm, phương án của model A phải xuất hiện ở cả vị trí A lẫn B
    pos = {build_judge_messages("SYS", ft, {**disputes[0], "start": i, "end": i + 20}, seed="x")[1]["A"]
           for i in range(40)}
    assert pos == {"a", "b"}, pos
    one_side = build_judge_messages("SYS", ft, disputes[1], seed="art1")[1]
    assert sorted(one_side.values()) == ["a", "b"] and "C" not in one_side
    assert parse_judge_answer(" B.", list(mapping)) == "B" and parse_judge_answer("**A**", ["A", "B"]) == "A"
    assert parse_judge_answer("C", ["A", "B"]) is None

    # luật guideline
    kept, st3 = apply_guideline_rules([
        {"text": "AI", "label": "PRODUCT"}, {"text": "Thông tư", "label": "DOC"},
        {"text": "Thông tư 52/2024", "label": "DOC"}, {"text": "Luật Đất đai 2024", "label": "DOC"},
        {"text": "Bộ luật Hình sự", "label": "DOC"}, {"text": "VN-Index", "label": "DOC"},
        {"text": "ung thư vú", "label": "DOC"}, {"text": "20 tỷ đồng", "label": "DOC"},
        {"text": "chị Hồng", "label": "PER"}, {"text": " ".join(["a"] * 17), "label": "ORG"},
    ])
    assert [(k["text"], k["label"]) for k in kept] == [
        ("Thông tư 52/2024", "DOC"), ("Luật Đất đai 2024", "DOC"),
        ("Bộ luật Hình sự", "DOC"), ("VN-Index", "PRODUCT")], kept
    assert standardize_category("Y Tế") == "Sức Khỏe"
    assert "## 8." not in build_system_prompt() and "Bảng phân xử" in build_system_prompt()
    print("[+] selftest OK")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        _selftest()
