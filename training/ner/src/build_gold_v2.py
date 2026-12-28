"""
================================================================================
GHÉP NHÃN 2 MODEL + TRỌNG TÀI -> BỘ DỮ LIỆU NER v2
================================================================================
Thứ tự xử lý mỗi bài:
1. Span 2 model trùng khớp (vị trí + nhãn)           -> giữ (src = "agree")
2. Cụm bất đồng: theo lựa chọn của trọng tài (chữ cái đã xáo -> đổi về nguồn qua "mapping") -> (src = "judge")
   Không có quyết định (chưa chạy judge / trả lời lỗi) -> theo --fallback (mặc định: model A)
3. Làm sạch (bóc danh xưng PER, ranh giới từ, trùng lặp, chồng lấn) + luật guideline
4. Lọc danh từ chung (span không chữ hoa/chữ số) và các luật sau phản biện (ner_common.final_filters):
   PER chỉ có chữ cái viết tắt, tên chung đứng một mình (CLB, Công an...), chữ hoa chỉ do đứng đầu câu
   (tra tần suất trên kho 28.746 bài), hoán dụ cố định (Nhà Trắng -> ORG), "miền Trung", tách viết tắt
   trong ngoặc "Tổng cục X (KTO)" -> 2 span
5. Lan truyền trong bài (src = "propagated"), có điều kiện:
   - chuỗi được gán >= 2 lần cùng nhãn, hoặc là tên >= 2 âm tiết viết hoa toàn bộ (EVENT/PRODUCT hay bị sót);
   - không bị trọng tài bác ở đâu trong bài; không phải mọi lần gán đều nằm ở đầu câu;
   - không lan vào vị trí đầu câu nếu dạng viết thường là từ thông dụng ("Anh" đại từ);
   - không lan vào giữa một tên dài hơn ("Nga" trong "Đảng nước Nga Thống nhất").
6. Làm sạch + luật lần 2, rồi gán ORG cho cơ quan không mơ hồ nằm trong chức danh
   ("Thủ tướng Chính phủ" -> ORG "Chính phủ", guideline G6; src = "rule_org_in_title")

Chạy 2 lượt: lượt 1 gom chuỗi ứng viên để đếm tần suất dạng viết hoa/viết thường trên data/silver.

Cách dùng:
  python src/build_gold_v2.py [--test 100] [--fallback a|b|none]
================================================================================
"""

import re
import sys
import json
import argparse
from pathlib import Path
from collections import Counter, defaultdict

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from ner_common import (V2_DIR, DATA_DIR, diff_annotations, parse_judge_answer, apply_guideline_rules,
                        _find_bounded, preprocess_votes, dispute_signature, drop_common_nouns, final_filters,
                        add_org_in_title, is_sentence_initial, capitalized_neighbor, CommonWordOracle,
                        NAME_FORMING_HEADS)
from clean_dataset import clean_spans_for_article

OUT_DIR = V2_DIR
VOTERS = ("qwen72", "llama70")
OUTPUT_FILE = OUT_DIR / "ner_gold_v2.jsonl"
REPORT_FILE = OUT_DIR / "build_report_v2.json"


def resolve_article(ents_a, ents_b, judge_rec, fallback, stats):
    agreed, disputes = diff_annotations(ents_a, ents_b)
    kept = [{**e, "src": "agree"} for e in agreed]
    rejected_texts = set()
    answers = None
    if judge_rec:
        if judge_rec.get("dispute_sig") == dispute_signature(disputes):
            answers = judge_rec["answers"]
        else:
            stats["judge_sig_mismatch_articles"] += 1

    for i, d in enumerate(disputes):
        options = {"a": d["a"], "b": d["b"], "none": []}
        choice = None
        if answers:
            letter = parse_judge_answer(answers[i]["raw"], answers[i]["options"])
            # thứ tự phương án đã bị xáo -> đổi chữ cái về nguồn (model A / model B / không gán)
            mapping = answers[i].get("mapping") or {"A": "a", "B": "b", "C": "none"}
            choice = mapping.get(letter) if letter else None
        src = "judge"
        if choice is None:
            stats["no_judge_decision"] += 1
            choice = fallback
            src = "fallback"
        stats[f"choice_{choice}"] += 1
        chosen = options[choice]
        kept.extend({**e, "src": src} for e in chosen)
        chosen_keys = {(e["start_char"], e["end_char"]) for e in chosen}
        for e in d["a"] + d["b"]:
            if (e["start_char"], e["end_char"]) not in chosen_keys:
                rejected_texts.add(e["text"])
    return kept, rejected_texts


def _multiword_proper(text):
    """>= 2 từ, từ nào cũng giống tên riêng: viết hoa đầu, là số, hoặc có chữ hoa bên trong ("iPhone 18 Pro")."""
    words = text.split()
    return len(words) >= 2 and all(w[:1].isdigit() or any(ch.isupper() for ch in w) for w in words)


def x_all_inside(spans, s, e):
    return all(s <= x["start_char"] and x["end_char"] <= e for x in spans)


def propagate(full_text, ents, rejected_texts, oracle, stats):
    ents = list(ents)
    labels = defaultdict(set)
    counts = Counter()
    all_initial = defaultdict(lambda: True)
    for e in ents:
        labels[e["text"]].add(e["label"])
        counts[e["text"]] += 1
        all_initial[e["text"]] &= is_sentence_initial(full_text, e["start_char"])
    taken = sorted((e["start_char"], e["end_char"]) for e in ents)

    def free(s, e):
        return all(e <= ts or te <= s for ts, te in taken)

    added = []
    for text, labs in labels.items():
        if len(labs) != 1 or text in rejected_texts or len(text) < 2:
            continue
        if counts[text] < 2 and not _multiword_proper(text):
            continue
        if all_initial[text]:  # mọi lần gán đều ở đầu câu -> chữ hoa có thể chỉ do đầu câu ("Mật ong")
            stats["propagate_skip_all_initial_source"] += 1
            continue
        label = next(iter(labs))
        pos = _find_bounded(full_text, text, 0)
        while pos != -1:
            end = pos + len(text)
            inner = [x for x in ents if x["start_char"] < end and pos < x["end_char"]]
            # chỉ nâng khi bên trong có đúng 1 span ngắn: không gộp 2 thực thể ("Việt Nam" + "Mông Cổ") thành 1
            if (len(inner) == 1 and _multiword_proper(text) and x_all_inside(inner, pos, end)
                    and not any(x["start_char"] == pos and x["end_char"] == end for x in inner)):
                # Nhất quán ranh giới trong bài: tên dài đã được gán ở chỗ khác ("iPhone 18 Pro"),
                # ở đây chỉ có span ngắn nằm bên trong ("iPhone") -> nâng thành tên dài
                for x in inner:
                    ents.remove(x)
                    taken.remove((x["start_char"], x["end_char"]))
                added.append({"text": text, "label": label, "start_char": pos, "end_char": end, "src": "propagated"})
                taken.append((pos, end))
                stats["propagate_upgraded_nested"] += 1
            elif free(pos, end):
                prev = re.search(r"(\w+) $", full_text[max(0, pos - 30):pos])
                if is_sentence_initial(full_text, pos) and (oracle.lower_dominant(text) or oracle.is_common(text.split()[0])):
                    stats["propagate_skip_initial_common_target"] += 1   # "Anh" đại từ đầu câu
                elif capitalized_neighbor(full_text, pos, end, taken):
                    stats["propagate_skip_inside_longer_name"] += 1      # "Nga" trong "...Nga Thống nhất"
                elif label == "PER" and prev and prev.group(1) in NAME_FORMING_HEADS:
                    stats["propagate_skip_per_in_place_or_award"] += 1   # "Huân chương Hồ Chí Minh"
                else:
                    added.append({"text": text, "label": label, "start_char": pos, "end_char": end, "src": "propagated"})
                    taken.append((pos, end))
            pos = _find_bounded(full_text, text, end)
    stats["propagated"] += len(added)
    return ents + added


def run_rules(ents, stats):
    kept, st = apply_guideline_rules(ents)
    for k, v in st.items():
        stats[f"rule_{k}"] += v
    return kept


def clean_keep_src(full_text, ents, stats):
    """clean_spans_for_article bỏ mất trường src -> gắn lại theo vị trí kết thúc (bóc danh xưng chỉ đổi start)."""
    src_by_end = {(e["end_char"], e["label"]): e.get("src", "") for e in ents}
    cleaned, st = clean_spans_for_article(full_text, ents)
    for k in ("pure_title_dropped", "title_prefix_stripped", "boundary_violation_dropped",
              "exact_duplicate_dropped", "overlap_dropped"):
        stats[f"clean_{k}"] += st[k]
    return [{**e, "src": src_by_end.get((e["end_char"], e["label"]), "")} for e in cleaned]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--test", type=int, default=0, help="chỉ ghép N bài giống lệnh modal --test N")
    ap.add_argument("--fallback", choices=["a", "b", "none"], default="a",
                    help="cụm bất đồng chưa có quyết định trọng tài thì lấy theo model A / B / không gán")
    args = ap.parse_args()

    sys.path.insert(0, str(Path(__file__).parent))
    from modal_label_v2 import load_articles, load_jsonl_by_id, JUDGE_FILE, tag_path

    articles = load_articles(args.test)
    tags = {k: load_jsonl_by_id(tag_path(k)) for k in VOTERS}
    judge = load_jsonl_by_id(JUDGE_FILE)

    stats = Counter()
    src_counter = Counter()

    # Lượt 1: phân xử + làm sạch; gom chuỗi ứng viên cho bộ đếm tần suất
    stage1 = []
    for a in articles:
        aid = a["article_id"]
        if not all(aid in tags[k] for k in VOTERS):
            stats["skipped_missing_tags"] += 1
            continue
        full_text = a["full_text"]
        ents, rejected = resolve_article(preprocess_votes(full_text, tags[VOTERS[0]][aid]["entities"]),
                                         preprocess_votes(full_text, tags[VOTERS[1]][aid]["entities"]),
                                         judge.get(aid), args.fallback, stats)
        # bóc danh xưng trước, rồi mới áp luật độ dài/blacklist (PER kèm chức danh dài không bị loại oan)
        ents = run_rules(clean_keep_src(full_text, ents, stats), stats)
        ents, n_common = drop_common_nouns(ents)
        stats["final_common_noun_dropped"] += n_common
        stage1.append((a, ents, rejected))

    candidates = {e["text"] for _, ents, _ in stage1 for e in ents if e["label"] != "PER" and e["text"][:1].isupper()}
    print(f"[*] Đếm tần suất {len(candidates)} chuỗi ứng viên trên data/silver ...", flush=True)
    oracle = CommonWordOracle(candidates, DATA_DIR / "silver")

    # Lượt 2: luật sau phản biện -> lan truyền có điều kiện -> làm sạch lần 2 -> tổ chức trong chức danh
    records = []
    for a, ents, rejected in stage1:
        aid, full_text = a["article_id"], a["full_text"]
        ents = final_filters(aid, full_text, ents, oracle, stats)
        ents = propagate(full_text, ents, rejected, oracle, stats)
        ents = run_rules(clean_keep_src(full_text, ents, stats), stats)
        ents, n_common = drop_common_nouns(ents)
        stats["final_common_noun_dropped"] += n_common
        ents = final_filters(aid, full_text, ents, oracle, stats)
        ents = add_org_in_title(full_text, ents, stats)
        src_counter.update(e["src"] for e in ents)

        records.append({
            "article_id": aid,
            "source": a.get("source", ""),
            "category": a.get("category", ""),
            "standardized_category": a["standardized_category"],
            "title": a.get("title", ""),
            "url": a.get("url", ""),
            "published_at": a.get("published_at", ""),
            "word_count": int(a.get("word_count") or 0),
            "full_text": full_text,
            "entities": ents,
            "entity_count": len(ents),
        })

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    labels = Counter(e["label"] for r in records for e in r["entities"])
    report = {
        "articles": len(records),
        "mentions": sum(labels.values()),
        "labels": dict(labels.most_common()),
        "mention_source": dict(src_counter.most_common()),
        "fallback_policy": args.fallback,
        "steps": dict(sorted(stats.items())),
    }
    REPORT_FILE.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\n[+] Đã ghi {len(records)} bài -> {OUTPUT_FILE}")


if __name__ == "__main__":
    main()
