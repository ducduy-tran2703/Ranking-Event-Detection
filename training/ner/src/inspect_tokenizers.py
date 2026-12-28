"""
================================================================================
KIỂM TRA TOKENIZER CỦA 2 MODEL ĐÍCH TRÊN data/ner_splits/
================================================================================
Trả lời trước khi train:
  1. Độ dài (token) mỗi bài có vượt trần của model không?
       BamiBERT 2048 (max_position_embeddings 2050), Longformer-PhoBERT 4096.
  2. Tỷ lệ <unk>.
  3. Trần độ chính xác do tokenizer: gán nhãn token theo span ký tự rồi đọc ngược ra span,
     bao nhiêu % thực thể khôi phục đúng?

Cách đưa dữ liệu vào từng model (rút ra từ kiểm tra này):
  - BamiBERT: byte-level BPE (token "Ġ..."), fast. Pre-tokenizer gốc chỉ tách theo khoảng trắng và .,!?
    nên token vắt qua ranh giới thực thể ("Nam-" trong "Việt Nam-Thái Lan", "Nam;") -> tokenize thẳng
    full_text mất ~1,4% span (dòng "bamibert_raw_text"). Cách dùng: tokenize từng phần tử `units` với
    is_split_into_words=True, tự thêm " " trước đơn vị có khoảng trắng đứng trước (giữ "Ġ", không lệch
    phân phối pretrain; số token gần như không đổi). Token đầu của mỗi đơn vị mang nhãn, còn lại -100.
  - Longformer-PhoBERT: tokenizer slow, BPE theo từng từ cách nhau bởi khoảng trắng -> tokenize từng
    phần tử `words` (dạng VnCoreNLP), subword đầu mang nhãn, các subword sau -> -100.

Cách dùng:
  python src/inspect_tokenizers.py [--limit 200]
Đầu ra: data/ner_splits/tokenizer_report.json
================================================================================
"""

import sys
import json
import argparse
from collections import Counter

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from transformers import AutoTokenizer
from transformers.utils import logging as hf_logging

from prepare_ner_data import OUT_DIR, spans_from_bio, bio_tags

hf_logging.set_verbosity_error()

MODELS = {
    "bamibert": {"hf_id": "Qualcomm-AI-Research/BamiBERT", "max_len": 2048},
    "bamibert_raw_text": {"hf_id": "Qualcomm-AI-Research/BamiBERT", "max_len": 2048},  # đối chứng
    "longformer_phobert": {"hf_id": "bluenguyen/longformer-phobert-base-4096", "max_len": 4096},
}


def percentiles(xs):
    xs = sorted(xs)
    pick = lambda q: xs[min(len(xs) - 1, int(q * len(xs)))]
    return {"p50": pick(0.5), "p95": pick(0.95), "p99": pick(0.99), "max": xs[-1], "mean": round(sum(xs) / len(xs), 1)}


def bamibert_pieces(tok, text, offsets):
    """Tokenize từng đơn vị; đơn vị có khoảng trắng (hoặc đầu văn bản) đứng trước -> thêm " " để ra "Ġ..."."""
    words = [(" " if s == 0 or text[s - 1].isspace() else "") + text[s:e] for s, e in offsets]
    return tok(words, is_split_into_words=True, add_special_tokens=True)


def bamibert_raw_view(tok, art):
    """Đối chứng: tokenize thẳng full_text (pre-tokenizer gốc), gán nhãn theo offset."""
    text = art["full_text"]
    enc = tok(text, return_offsets_mapping=True, add_special_tokens=True)
    units = []
    for s, e in enc["offset_mapping"]:
        if s == e:
            continue
        while s < e and text[s].isspace():  # offset byte-level BPE gồm cả khoảng trắng đứng trước
            s += 1
        units.append((s, e))
    unk = sum(1 for i in enc["input_ids"] if i == tok.unk_token_id)
    return len(enc["input_ids"]), unk, spans_from_bio(units, bio_tags(units, art["entities"]))


def bamibert_view(tok, art):
    enc = bamibert_pieces(tok, art["full_text"], art["unit_offsets"])
    word_ids = enc.word_ids()
    has_token = {w for w in word_ids if w is not None}
    units = [tuple(o) for i, o in enumerate(art["unit_offsets"]) if i in has_token]
    tags = [t for i, t in enumerate(art["unit_tags"]) if i in has_token]
    unk = sum(1 for i in enc["input_ids"] if i == tok.unk_token_id)
    return len(enc["input_ids"]), unk, spans_from_bio(units, tags)


def phobert_view(tok, art, cache):
    n, unk, units, tags = 2, 0, [], []  # <s> ... </s>
    for w, off, t in zip(art["words"], art["word_offsets"], art["word_tags"]):
        pieces = cache.get(w)
        if pieces is None:
            pieces = cache[w] = tok.tokenize(w)
        n += len(pieces)
        unk += sum(1 for p in pieces if p == tok.unk_token)
        if pieces:  # subword đầu mang nhãn
            units.append(tuple(off))
            tags.append(t)
    return n, unk, spans_from_bio(units, tags)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="chỉ kiểm tra N bài mỗi tập")
    args = ap.parse_args()

    toks = {k: AutoTokenizer.from_pretrained(v["hf_id"]) for k, v in MODELS.items()}
    # BamiBERT không khai báo model_max_length (mặc định 1e30); max_position_embeddings = 2050
    for k, v in MODELS.items():
        toks[k].model_max_length = v["max_len"]
    print({k: f"{type(t).__name__} fast={t.is_fast}" for k, t in toks.items()})
    cache = {}
    report = {"models": MODELS, "splits": {}}

    for split in ("train", "val", "test"):
        arts = [json.loads(l) for l in (OUT_DIR / f"{split}.jsonl").open(encoding="utf-8")]
        if args.limit:
            arts = arts[:args.limit]
        rep = {}
        for name, tok in toks.items():
            lens, unk, total, gold_n, hit, lost = [], 0, 0, 0, 0, Counter()
            for a in arts:
                if name == "bamibert":
                    n, u, spans = bamibert_view(tok, a)
                elif name == "bamibert_raw_text":
                    n, u, spans = bamibert_raw_view(tok, a)
                else:
                    n, u, spans = phobert_view(tok, a, cache)
                lens.append(n)
                unk += u
                total += n
                gold = {(e["start_char"], e["end_char"], e["label"]) for e in a["entities"]}
                got = set(spans)
                gold_n += len(gold)
                hit += len(gold & got)
                for s, e, l in sorted(gold - got)[:3]:
                    lost[a["full_text"][max(0, s - 15):e + 15].replace("\n", " ")] += 1
            max_len = MODELS[name]["max_len"]
            rep[name] = {
                "tokens_per_article": percentiles(lens),
                "articles_over_max_len": sum(1 for x in lens if x > max_len),
                "unk_rate": round(unk / total, 6),
                "entity_recoverable_rate": round(hit / gold_n, 5),
                "entities_lost": gold_n - hit,
                "lost_examples": [k for k, _ in lost.most_common(8)],
            }
        report["splits"][split] = rep
        print(f"\n== {split} ({len(arts)} bài)")
        for name, r in rep.items():
            print(f"  {name:20s} token {r['tokens_per_article']}  >max: {r['articles_over_max_len']}  "
                  f"unk: {r['unk_rate']:.4%}  khôi phục span: {r['entity_recoverable_rate']:.3%} "
                  f"(mất {r['entities_lost']})")
            for ex in r["lost_examples"][:4]:
                print(f"      mất: …{ex}…")

    out = OUT_DIR / "tokenizer_report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nGhi {out}")


if __name__ == "__main__":
    main()
