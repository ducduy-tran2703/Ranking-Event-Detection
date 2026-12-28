"""
================================================================================
BƯỚC 1: LÀM SẠCH VÀ CHUẨN HÓA DỮ LIỆU NER (CLEANING, TITLES STRIPPING & SPAN RESOLUTION)
================================================================================
Chức năng:
1. Bóc tách danh xưng / chức vụ khỏi tên người (Title/Honorific Stripping cho nhãn PER):
   - Bỏ 'HLV', 'Thủ tướng', 'Tổng Bí thư', 'Chủ tịch', 'Bộ trưởng', 'ông', 'bà', 'GS. TS', 'Đại tướng'...
   - Ví dụ: 'HLV Park Hang-seo' -> 'Park Hang-seo', 'Thủ tướng Lê Minh Hưng' -> 'Lê Minh Hưng'.
2. Loại bỏ các chức danh thuần túy không có tên người đi kèm:
   - Ví dụ: 'Thủ tướng', 'Thủ tướng Chính phủ', 'Chủ tịch nước', 'Tổng Bí thư'...
3. Khử lỗi vi phạm ranh giới từ (Word boundary check): Không khớp thực thể vào ruột từ
   (ví dụ: loại bỏ 'Nga' trong 'Ngay', 'AI' trong 'OpenAI', 'Mac' trong 'MacBook', 'X' trong 'SpaceX').
4. Khử trùng lặp chính xác (Exact span deduplication): Cùng start_char và end_char.
5. Giải quyết chồng lấn thực thể (Overlapping / Nested Span Resolution) theo thuật toán
   Longest-Match (ưu tiên thực thể dài nhất bao trùm, đảm bảo tính chất Flat NER 100%).
6. Lọc bỏ các nhãn ngoại lai (chỉ giữ 6 nhãn mục tiêu: PER, ORG, LOC, EVENT, DOC, PRODUCT).
7. Chuẩn hóa Unicode NFC toàn diện trên văn bản và span.
8. Xuất báo cáo thống kê chi tiết trước và sau khi làm sạch.
================================================================================
"""

import os
import sys
import json
import re
import unicodedata
from pathlib import Path
from collections import Counter

from ner_common import SAMPLE_FILE, V1_DIR, standardize_category

# Đảm bảo UTF-8 console
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if sys.stderr and hasattr(sys.stderr, "reconfigure"):
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass

VALID_LABELS = {"PER", "ORG", "LOC", "EVENT", "DOC", "PRODUCT"}

# Danh sách tiền tố chức vụ, danh xưng cần bóc tách khỏi PER
TITLE_PREFIXES = [
    r'Tổng Bí thư, Chủ tịch nước',
    r'Tổng Bí thư',
    r'Chủ tịch nước',
    r'Phó Chủ tịch Thường trực Quốc hội',
    r'Phó Chủ tịch Quốc hội',
    r'Chủ tịch Quốc hội',
    r'Phó Chủ tịch UBND',
    r'Chủ tịch UBND',
    r'Phó Chủ tịch HĐND',
    r'Chủ tịch HĐND',
    r'Phó Chủ tịch nước',
    r'Phó Chủ tịch',
    r'Chủ tịch',
    r'Phó Thủ tướng Thường trực Chính phủ',
    r'Phó Thủ tướng Thường trực',
    r'Phó Thủ tướng',
    r'Thủ tướng Chính phủ',
    r'Thủ tướng',
    r'Phó Bí thư Thường trực',
    r'Phó Bí thư',
    r'Bí thư Tỉnh ủy',
    r'Bí thư Thành ủy',
    r'Bí thư Trung ương Đảng',
    r'Bí thư',
    # lookahead phải phân biệt hoa/thường (?-i:...), nếu không "chính Nguyễn" trong "Tài chính Nguyễn" cũng khớp
    r'Bộ trưởng Bộ [A-ZÀ-Ỹa-ỹ\s,]+?(?=(?-i:[A-ZĐÀ-Ỹ][a-zđà-ỹ]+\s+[A-ZĐÀ-Ỹ]))',
    r'Thứ trưởng Bộ [A-ZÀ-Ỹa-ỹ\s,]+?(?=(?-i:[A-ZĐÀ-Ỹ][a-zđà-ỹ]+\s+[A-ZĐÀ-Ỹ]))',
    r'Bộ trưởng',
    r'Thứ trưởng',
    r'Viện trưởng',
    r'Phó Viện trưởng',
    r'Tổng Giám đốc',
    r'Phó Giám đốc',
    r'Giám đốc',
    r'Cục trưởng',
    r'Chi cục trưởng',
    r'Trưởng ban',
    r'Phó Trưởng ban',
    r'Đại tướng',
    r'Thượng tướng',
    r'Trung tướng',
    r'Thiếu tướng',
    r'Đại tá',
    r'Thượng tá',
    r'Trung tá',
    r'Thiếu tá',
    r'Đại úy',
    r'Thượng úy',
    r'Trung úy',
    r'Thiếu úy',
    r'Anh hùng Lực lượng vũ trang nhân dân',
    r'Anh hùng Lao động',
    r'Thầy thuốc Nhân dân',
    r'Thầy thuốc ưu tú',
    r'Nhà giáo Nhân dân',
    r'Nhà giáo ưu tú',
    r'NSND',
    r'NSƯT',
    r'GS\.?\s*TS\.?',
    r'PGS\.?\s*TS\.?',
    r'GS\.?',
    r'PGS\.?',
    r'TS\.?',
    r'ThS\.?',
    r'BS\.?\s*CKI{1,2}\.?',
    r'BS\.?',
    r'Giáo sư',
    r'Phó giáo sư',
    r'Tiến sĩ',
    r'Thạc sĩ',
    r'Bác sĩ chuyên khoa (?:I{1,2}|1|2)',
    r'Bác sĩ',
    r'Kỹ sư',
    r'Nhà báo',
    r'Luật sư',
    r'HLV trưởng',
    r'Tân HLV',
    r'tân HLV',
    r'HLV',
    r'huấn luyện viên trưởng',
    r'huấn luyện viên',
    r'Chủ nhiệm',
    r'Phó Chủ nhiệm',
    r'Nghệ sĩ Nhân dân',
    r'Nghệ sĩ Ưu tú',
    r'nghệ sĩ',
    r'ca sĩ',
    r'diễn viên',
    r'đạo diễn',
    r'Mr\.',
    r'Ms\.',
    r'Mrs\.'
]

# Danh xưng thân tộc (xem kinship_should_strip):
# - viết thường ("ông Trump", "chị Hồng") -> luôn bóc;
# - viết hoa "Anh/Chị/Em" -> chỉ bóc khi phần còn lại >= 2 âm tiết ("Anh Tuấn", "Anh Đức" có thể là tên);
# - viết hoa khác ("Ông Trump", "Bà Trần Thị Trang") -> bóc, trừ các tên riêng cố định.
KINSHIP_PREFIXES = [r'ông', r'bà', r'bác', r'chú', r'cô', r'anh', r'chị', r'em', r'cụ', r'thầy']
KINSHIP_FIXED_NAMES = {'Bác Hồ', 'Bác Tôn', 'Chú Ba', 'Anh Ba', 'Cụ Hồ'}

# Kết thúc tiền tố: ranh giới từ, hoặc ngay sau dấu chấm/khoảng trắng (cho "TS.", "Bộ trưởng Bộ X ");
# sau đó nuốt luôn dấu phân cách giữa các danh xưng ghép ("thạc sĩ - bác sĩ", "Tiến sĩ, bác sĩ").
_PREFIX_END = r'(?:\b|(?<=[.\s]))[\s,\-–.]*'
PREFIX_REGEX = re.compile(r'^(' + '|'.join(TITLE_PREFIXES) + r')' + _PREFIX_END, re.IGNORECASE)
KINSHIP_REGEX = re.compile(r'^(' + '|'.join(KINSHIP_PREFIXES) + r')\b[\s,]*', re.IGNORECASE)


def kinship_should_strip(slice_text, m):
    rest = slice_text[m.end():].split()
    if not rest or slice_text.strip() in KINSHIP_FIXED_NAMES:
        return False
    prefix = m.group(1)
    if prefix.islower():
        return True
    if prefix.lower() in ('anh', 'chị', 'em'):
        return len(rest) >= 2
    return True

# Tập hợp các danh từ chức danh đứng một mình (cần loại bỏ hoàn toàn nếu dán nhãn PER)
PURE_TITLES = {
    'thủ tướng', 'thủ tướng chính phủ', 'phó thủ tướng', 'phó thủ tướng thường trực',
    'chủ tịch', 'chủ tịch nước', 'chủ tịch quốc hội', 'phó chủ tịch', 'phó chủ tịch nước', 'phó chủ tịch quốc hội',
    'chủ tịch ubnd', 'chủ tịch hđnd', 'phó chủ tịch ubnd', 'phó chủ tịch hđnd',
    'tổng bí thư', 'tổng bí thư, chủ tịch nước', 'bí thư', 'phó bí thư', 'bí thư tỉnh ủy', 'bí thư thành ủy',
    'bộ trưởng', 'thứ trưởng', 'viện trưởng', 'phó viện trưởng', 'giám đốc', 'phó giám đốc', 'tổng giám đốc',
    'cục trưởng', 'chi cục trưởng', 'trưởng ban', 'phó trưởng ban', 'đại biểu', 'đại biểu quốc hội',
    'chủ nhiệm', 'phó chủ nhiệm', 'chủ nhiệm văn phòng chủ tịch nước',
    'hlv', 'hlv trưởng', 'huấn luyện viên', 'huấn luyện viên trưởng', 'trọng tài',
    'đại tướng', 'thượng tướng', 'trung tướng', 'thiếu tướng', 'đại tá', 'thượng tá', 'trung tá', 'thiếu tá',
    'bác sĩ', 'luật sư', 'cán bộ', 'công chức', 'nghệ sĩ', 'ca sĩ', 'diễn viên'
}

def normalize_nfc(s):
    return unicodedata.normalize("NFC", s or "")

def clean_spans_for_article(full_text, entities):
    """
    Làm sạch danh sách thực thể của 1 bài báo:
    - Bóc tách danh xưng / chức danh cho PER
    - Kiểm tra ranh giới từ
    - Khử trùng lặp
    - Xử lý chồng lấn (Longest Match)
    - Trả về: (cleaned_entities, stats_dict)
    """
    norm_text = normalize_nfc(full_text)
    stats = {
        "raw_count": len(entities),
        "invalid_label_dropped": 0,
        "pure_title_dropped": 0,
        "title_prefix_stripped": 0,
        "boundary_violation_dropped": 0,
        "exact_duplicate_dropped": 0,
        "overlap_dropped": 0,
        "final_count": 0
    }

    # 1. Lọc nhãn hợp lệ, bóc tách danh xưng PER & kiểm tra ranh giới từ
    valid_candidates = []
    for ent in entities:
        if not isinstance(ent, dict):
            continue
        label = str(ent.get("label", "")).strip()
        text = str(ent.get("text", "")).strip()
        start = ent.get("start_char")
        end = ent.get("end_char")

        if start is None or end is None or start >= end or start < 0 or end > len(norm_text):
            continue

        # Kiểm tra nhãn trong schema
        if label not in VALID_LABELS:
            stats["invalid_label_dropped"] += 1
            continue

        slice_text = norm_text[start:end]

        # 1.1 XỬ LÝ DANH XƯNG / CHỨC VỤ CHO NHÃN PER
        if label == "PER":
            # Nếu là chức danh thuần túy đứng một mình -> Bỏ
            if slice_text.lower().strip() in PURE_TITLES:
                stats["pure_title_dropped"] += 1
                continue

            # Bóc tách tiền tố chức vụ nếu có (lặp lại để bóc tách các tiền tố kép như TS.BS, GS.TS, BS.CKII...)
            stripped_any = False
            while True:
                m = PREFIX_REGEX.match(slice_text)
                if not m:
                    m = KINSHIP_REGEX.match(slice_text)
                    if not m or not kinship_should_strip(slice_text, m):
                        break
                clean_name = slice_text[m.end():].strip()
                if not clean_name or clean_name.lower() in PURE_TITLES:
                    stats["pure_title_dropped"] += 1
                    slice_text = ""
                    break

                # Tìm vị trí chính xác của clean_name trên norm_text
                new_start = norm_text.find(clean_name, start)
                if new_start != -1 and new_start < end:
                    new_end = new_start + len(clean_name)
                    slice_text = clean_name
                    start = new_start
                    end = new_end
                    stripped_any = True
                else:
                    stats["pure_title_dropped"] += 1
                    slice_text = ""
                    break

            if stripped_any:
                stats["title_prefix_stripped"] += 1
            if not slice_text:
                continue

        # 1.2 Kiểm tra ranh giới từ: ký tự liền trước và liền sau không được là chữ cái/chữ số
        before_char = norm_text[start - 1] if start > 0 else " "
        after_char = norm_text[end] if end < len(norm_text) else " "

        if before_char.isalnum() or after_char.isalnum():
            stats["boundary_violation_dropped"] += 1
            continue

        valid_candidates.append({
            "text": slice_text,
            "label": label,
            "start_char": start,
            "end_char": end,
            "length": end - start
        })

    # 2. Khử trùng lặp chính xác (Exact Duplicates)
    unique_candidates = []
    seen_spans = set()
    for ent in valid_candidates:
        key = (ent["start_char"], ent["end_char"])
        if key in seen_spans:
            stats["exact_duplicate_dropped"] += 1
        else:
            seen_spans.add(key)
            unique_candidates.append(ent)

    # 3. Thuật toán Longest-Match Span Resolution (Flat NER)
    unique_candidates.sort(key=lambda x: (-x["length"], x["start_char"]))

    accepted_entities = []
    for cand in unique_candidates:
        c_start = cand["start_char"]
        c_end = cand["end_char"]

        has_overlap = False
        for acc in accepted_entities:
            a_start = acc["start_char"]
            a_end = acc["end_char"]
            if max(c_start, a_start) < min(c_end, a_end):
                has_overlap = True
                break

        if has_overlap:
            stats["overlap_dropped"] += 1
        else:
            accepted_entities.append(cand)

    # Sắp xếp lại theo thứ tự xuất hiện tự nhiên (start_char tăng dần)
    accepted_entities.sort(key=lambda x: x["start_char"])

    final_entities = []
    for e in accepted_entities:
        final_entities.append({
            "text": e["text"],
            "label": e["label"],
            "start_char": e["start_char"],
            "end_char": e["end_char"]
        })

    stats["final_count"] = len(final_entities)
    return final_entities, stats


def main():
    input_file = V1_DIR / "ner_labeled_4000.jsonl"
    output_file = V1_DIR / "ner_gold_cleaned.jsonl"
    report_file = V1_DIR / "cleaning_report.json"

    if not input_file.exists():
        print(f"[!] Không tìm thấy file {input_file}")
        return

    print("=" * 80)
    print("BẮT ĐẦU LÀM SẠCH, BÓC TÁCH DANH XƯNG & CHUẨN HÓA NER (4.000 BÀI)")
    print("=" * 80)

    total_stats = {
        "total_articles": 0,
        "articles_with_entities": 0,
        "articles_without_entities": 0,
        "raw_mentions": 0,
        "final_mentions": 0,
        "invalid_label_dropped": 0,
        "pure_title_dropped": 0,
        "title_prefix_stripped": 0,
        "boundary_violation_dropped": 0,
        "exact_duplicate_dropped": 0,
        "overlap_dropped": 0,
        "labels_before": Counter(),
        "labels_after": Counter()
    }

    records_cleaned = []

    # File gán nhãn v1 không mang theo published_at -> lấy lại từ file sample gốc
    published_at = {}
    with open(SAMPLE_FILE, "r", encoding="utf-8") as f_s:
        for line in f_s:
            if line.strip():
                s = json.loads(line)
                published_at[s["article_id"]] = s.get("published_at", "")

    with open(input_file, "r", encoding="utf-8") as f_in:
        for line_idx, line in enumerate(f_in):
            if not line.strip():
                continue
            item = json.loads(line)
            total_stats["total_articles"] += 1

            raw_ents = item.get("entities", [])
            total_stats["raw_mentions"] += len(raw_ents)
            for e in raw_ents:
                total_stats["labels_before"][e.get("label", "UNKNOWN")] += 1

            full_text = item.get("full_text", "")
            cleaned_ents, s = clean_spans_for_article(full_text, raw_ents)

            total_stats["final_mentions"] += len(cleaned_ents)
            total_stats["invalid_label_dropped"] += s["invalid_label_dropped"]
            total_stats["pure_title_dropped"] += s["pure_title_dropped"]
            total_stats["title_prefix_stripped"] += s["title_prefix_stripped"]
            total_stats["boundary_violation_dropped"] += s["boundary_violation_dropped"]
            total_stats["exact_duplicate_dropped"] += s["exact_duplicate_dropped"]
            total_stats["overlap_dropped"] += s["overlap_dropped"]

            if cleaned_ents:
                total_stats["articles_with_entities"] += 1
            else:
                total_stats["articles_without_entities"] += 1

            for e in cleaned_ents:
                total_stats["labels_after"][e["label"]] += 1

            norm_full_text = normalize_nfc(full_text)
            record = {
                "article_id": item["article_id"],
                "source": item.get("source", ""),
                "category": item.get("category", ""),
                "standardized_category": standardize_category(item.get("standardized_category") or item.get("category", "")),
                "title": item.get("title", ""),
                "url": item.get("url", ""),
                "published_at": published_at.get(item["article_id"], ""),
                "word_count": item.get("word_count", 0),
                "full_text": norm_full_text,
                "entities": cleaned_ents,
                "entity_count": len(cleaned_ents)
            }
            records_cleaned.append(record)

    # Ghi file kết quả sạch
    print(f"[*] Đang ghi {len(records_cleaned)} bài sạch vào {output_file}...")
    with open(output_file, "w", encoding="utf-8") as f_out:
        for r in records_cleaned:
            f_out.write(json.dumps(r, ensure_ascii=False) + "\n")

    # Lưu báo cáo tổng kết
    report = {
        "total_articles": total_stats["total_articles"],
        "articles_with_entities": total_stats["articles_with_entities"],
        "articles_without_entities": total_stats["articles_without_entities"],
        "raw_mentions": total_stats["raw_mentions"],
        "final_mentions": total_stats["final_mentions"],
        "difference_cleaned": total_stats["raw_mentions"] - total_stats["final_mentions"],
        "cleaning_details": {
            "invalid_labels_removed": total_stats["invalid_label_dropped"],
            "pure_titles_removed_from_per": total_stats["pure_title_dropped"],
            "title_prefixes_stripped_from_per": total_stats["title_prefix_stripped"],
            "boundary_violations_removed": total_stats["boundary_violation_dropped"],
            "exact_duplicates_removed": total_stats["exact_duplicate_dropped"],
            "overlapping_spans_resolved": total_stats["overlap_dropped"]
        },
        "labels_before": dict(total_stats["labels_before"]),
        "labels_after": dict(total_stats["labels_after"])
    }

    with open(report_file, "w", encoding="utf-8") as f_rep:
        json.dump(report, f_rep, ensure_ascii=False, indent=2)

    print("\n" + "=" * 80)
    print("HOÀN TẤT LÀM SẠCH VÀ BÓC TÁCH DANH XƯNG BỘ DỮ LIỆU!")
    print(f"  - Tổng bài báo: {total_stats['total_articles']}")
    print(f"  - Số bài có thực thể: {total_stats['articles_with_entities']} ({total_stats['articles_with_entities']/total_stats['total_articles']*100:.1f}%)")
    print(f"  - Tổng mentions ban đầu: {total_stats['raw_mentions']:,}")
    print(f"  - Đã xử lý:")
    print(f"      + Bóc tách danh xưng (HLV, Thủ tướng, ông, bà...): {total_stats['title_prefix_stripped']:,} tên")
    print(f"      + Loại bỏ chức danh thuần túy khỏi PER: {total_stats['pure_title_dropped']:,}")
    print(f"      + Nhãn ngoại lai (DATE): {total_stats['invalid_label_dropped']}")
    print(f"      + Khớp vào ruột từ khác: {total_stats['boundary_violation_dropped']:,}")
    print(f"      + Trùng lặp span chính xác: {total_stats['exact_duplicate_dropped']:,}")
    print(f"      + Chồng lấn / Nested (giữ nhãn dài nhất): {total_stats['overlap_dropped']:,}")
    print(f"  - Tổng mentions sạch sau cùng: {total_stats['final_mentions']:,} (trung bình {total_stats['final_mentions']/total_stats['total_articles']:.1f} thực thể/bài)")
    print(f"  - File kết quả: {output_file.resolve()}")
    print(f"  - Báo cáo: {report_file.resolve()}")
    print("=" * 80)

if __name__ == "__main__":
    main()
