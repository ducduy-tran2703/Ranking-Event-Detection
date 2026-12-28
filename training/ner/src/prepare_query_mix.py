"""
================================================================================
DỮ LIỆU CHO 2 HƯỚNG HUẤN LUYỆN QUERY NER (BamiBERT + Longformer-PhoBERT)
================================================================================
Đầu vào : data/query_splits_v2/{train,val,test}.jsonl (build_query_dataset_v2.py)
          data/ner_splits/train.jsonl                (3.200 bài, đã có units + words)
Đầu ra  : data/ner_mix/query/{train,val,test}.jsonl  câu hỏi + `words` VnCoreNLP (cho Longformer)
          data/ner_mix/replay.jsonl                   đoạn trích + bài đầy đủ từ ner_splits/train (Hướng 1)
          data/ner_mix/mix_report.json

1. Câu hỏi: tách từ VnCoreNLP giống hệt prepare_ner_data.py (căn offset, tách dấu câu dính, bù ký tự sót).
   Chỉ train được cắt từ tại ranh giới thực thể gold; val/test giữ nguyên VnCoreNLP như lúc suy luận
   -> báo cáo tỷ lệ thực thể không khôi phục được ở mức `words` (trần của Longformer).
2. Replay (chỉ lấy từ ner_splits/train, không đụng val/test):
   - N_SNIPPETS đoạn trích = 1-3 dòng liền nhau (dòng = đoạn văn; "Tiêu đề: ..." / "Sapo: ..." cũng là dòng).
     Từ VnCoreNLP không bao giờ vắt qua 2 dòng (align_tokens) -> cắt theo dòng giữ nguyên units/words/tags.
   - N_FULL bài đầy đủ để giữ năng lực văn bản dài.
   - --lower-frac p: hạ chữ thường p phần đoạn trích (mặc định 0 = tắt). lower() giữ nguyên độ dài nên
     offset/nhãn không đổi; `words` được hạ theo (Longformer nhận chữ thường như lúc suy luận chữ thường).
Việc trộn + oversample làm lúc train (modal_train_ner.py --train-spec), không nhân bản file ở đây.
================================================================================
"""
import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

SRC = Path(__file__).resolve().parent
ROOT = SRC.parent
sys.path.insert(0, str(SRC))
from prepare_ner_data import (run_vncorenlp, align_tokens, split_inner_punct, fill_gaps,  # noqa: E402
                              split_at_boundaries, bio_tags, spans_from_bio, UNIT_RE)

QDIR = ROOT / "data" / "query_splits_v2"
NER_TRAIN = ROOT / "data" / "ner_splits" / "train.jsonl"
OUT = ROOT / "data" / "ner_mix"
SEED = 13


def add_words(rows, split, stats):
    lines = [r["full_text"] for r in rows]
    assert all("\n" not in t for t in lines)
    tokens = run_vncorenlp(lines)
    words_by_line = align_tokens(lines, tokens, stats)
    words_by_line = [fill_gaps(l, split_inner_punct(w, stats), stats) for l, w in zip(lines, words_by_line)]
    out = []
    for r, words in zip(rows, words_by_line):
        text = r["full_text"]
        ents = sorted(r["entities"], key=lambda e: e["start_char"])
        if split == "train":
            bounds = {e["start_char"] for e in ents} | {e["end_char"] for e in ents}
            words = split_at_boundaries(words, bounds, text, stats) if words else words
        offs = [(w[0][0], w[-1][1]) for w in words]
        wtags = bio_tags(offs, ents)
        gold = {(e["start_char"], e["end_char"], e["label"]) for e in ents}
        stats[f"{split}_entities"] += len(gold)
        stats[f"{split}_word_unrecoverable"] += len(gold - set(spans_from_bio(offs, wtags)))
        # units của bộ query phải tái lập đúng UNIT_RE
        assert [list(m.span()) for m in UNIT_RE.finditer(text)] == r["unit_offsets"]
        out.append({**r, "article_id": r["query_id"],
                    "words": ["_".join(s for _, _, s in w) for w in words],
                    "word_offsets": [list(x) for x in offs], "word_tags": wtags})
    return out


def cut(art, a, b, new_id):
    """Cắt bài [a, b) theo ranh giới dòng; dịch offset về 0. Không thực thể/từ nào vắt qua a hoặc b."""
    text = art["full_text"][a:b]
    ents = []
    for e in art["entities"]:
        if e["start_char"] >= a and e["end_char"] <= b:
            ents.append({**e, "start_char": e["start_char"] - a, "end_char": e["end_char"] - a})
        else:
            assert e["end_char"] <= a or e["start_char"] >= b, "thực thể vắt qua chỗ cắt"
    rec = {"article_id": new_id, "full_text": text, "entities": ents, "source_article": art["article_id"]}
    for kind in ("unit", "word"):
        keep = [i for i, (s, e) in enumerate(art[f"{kind}_offsets"]) if s >= a and e <= b]
        assert all(not (s < a < e or s < b < e) for s, e in art[f"{kind}_offsets"]), f"{kind} vắt qua chỗ cắt"
        rec[f"{kind}_offsets"] = [[art[f"{kind}_offsets"][i][0] - a, art[f"{kind}_offsets"][i][1] - a] for i in keep]
        rec[f"{kind}_tags"] = [art[f"{kind}_tags"][i] for i in keep]
        rec[f"{kind}s"] = [art[f"{kind}s"][i] for i in keep]
    # nhãn sau khi cắt phải khôi phục đúng thực thể trong đoạn (units luôn khôi phục 100% ở train)
    gold = {(e["start_char"], e["end_char"], e["label"]) for e in ents}
    assert set(spans_from_bio([tuple(o) for o in rec["unit_offsets"]], rec["unit_tags"])) == gold
    return rec


def lower_rec(rec):
    t = rec["full_text"].lower()
    assert len(t) == len(rec["full_text"])
    return {**rec, "full_text": t, "units": [u.lower() for u in rec["units"]],
            "words": [w.lower() for w in rec["words"]],
            "entities": [{**e, "text": t[e["start_char"]:e["end_char"]]} for e in rec["entities"]],
            "lowercased": True}


def build_replay(n_snip, n_full, lower_frac, rng, stats):
    arts = [json.loads(l) for l in open(NER_TRAIN, encoding="utf-8")]
    full_ids = set(a["article_id"] for a in rng.sample(arts, n_full))
    out = [dict(a, replay="full") for a in arts if a["article_id"] in full_ids]
    pool = [a for a in arts if a["article_id"] not in full_ids]
    for k in range(n_snip):
        a = rng.choice(pool)
        spans, pos = [], 0
        for line in a["full_text"].split("\n"):
            if line.strip():
                spans.append((pos, pos + len(line)))
            pos += len(line) + 1
        n = rng.choice((1, 1, 2, 3))
        i = rng.randrange(0, max(1, len(spans) - n + 1))
        s, e = spans[i][0], spans[min(i + n, len(spans)) - 1][1]
        rec = cut(a, s, e, f"{a['article_id']}#{k}")
        rec["replay"] = "snippet"
        if rng.random() < lower_frac:
            rec = lower_rec(rec)
            stats["snippets_lowercased"] += 1
        out.append(rec)
    stats["replay_full"] = n_full
    stats["replay_snippets"] = n_snip
    stats["replay_snippet_units_mean"] = round(sum(len(r["units"]) for r in out if r["replay"] == "snippet") / max(1, n_snip), 1)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--snippets", type=int, default=800)
    ap.add_argument("--full", type=int, default=300)
    ap.add_argument("--lower-frac", type=float, default=0.0)
    args = ap.parse_args()
    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    stats = Counter()
    (OUT / "query").mkdir(parents=True, exist_ok=True)
    for split in ("train", "val", "test"):
        rows = [json.loads(l) for l in open(QDIR / f"{split}.jsonl", encoding="utf-8")]
        rows = add_words(rows, split, stats)
        with open(OUT / "query" / f"{split}.jsonl", "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"[+] query/{split}: {len(rows)} câu")
    replay = build_replay(args.snippets, args.full, args.lower_frac, random.Random(SEED), stats)
    with open(OUT / "replay.jsonl", "w", encoding="utf-8") as f:
        for r in replay:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    rep = {"args": vars(args), "seed": SEED, "stats": dict(stats),
           "word_ceiling": {s: round(1 - stats[f"{s}_word_unrecoverable"] / max(1, stats[f"{s}_entities"]), 4)
                            for s in ("train", "val", "test")}}
    (OUT / "mix_report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(rep, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
