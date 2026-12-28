"""
================================================================================
HUẤN LUYỆN + ĐÁNH GIÁ NER: BamiBERT vs Longformer-PhoBERT TRÊN MODAL
================================================================================
Dữ liệu: data/ner_splits/{train,val,test}.jsonl (tạo bởi src/prepare_ner_data.py).
  - BamiBERT  <- `units` (âm tiết / dấu câu), tokenize is_split_into_words, thêm " " trước đơn vị có
                 khoảng trắng đứng trước để giữ token "Ġ..." như lúc pretrain.
  - Longformer-PhoBERT <- `words` (từ VnCoreNLP). Trọng số RobertaLong của model card được nạp vào
                 LongformerForTokenClassification chuẩn của transformers (cùng kiến trúc: RoBERTa +
                 query/key/value_global; chỉ đổi tiền tố "roberta." -> "longformer."), model tự pad
                 độ dài lên bội số attention_window (256). Không dùng global attention (NER chỉ cần ngữ
                 cảnh cục bộ, cửa sổ ±256 token).
Nhãn: token đầu của mỗi đơn vị/từ mang nhãn BIO, các token sau -> -100.

Chấm điểm (giống nhau cho 2 model): dự đoán BIO -> span ký tự qua offset -> so khớp tuyệt đối
(start, end, label) với `entities` gold. Báo cáo micro P/R/F1, F1 từng nhãn, macro-F1.

Tập test CHỈ dùng ở stage test; lúc train chỉ dùng val để chọn epoch tốt nhất + dừng sớm.

Cách dùng:
  modal run --detach src/modal_train_ner.py --stage query --tag 20261122 [--model bamibert] [--dry]
                                   (Query NER: Baseline / Hướng 1 fine-tune từ checkpoint / Hướng 2 train lại trên
                                    3.200 bài + câu hỏi ngắn x2; đánh giá query test + article test, tách lát kiểu chữ.
                                    Cần chạy trước: python src/prepare_query_mix.py. Kết quả: results/query_v2/)
  modal run src/modal_train_ner.py --stage qfetch --tag 20261122              (tải lại kết quả query nếu bị ngắt)
  modal run --detach src/modal_train_ner.py --stage train                     (2 model song song, 2 GPU)
  modal run --detach src/modal_train_ner.py --stage train --model bamibert    (1 model)
  modal run --detach src/modal_train_ner.py --stage train --seeds 43,44       (thêm seed, mỗi seed một run)
  modal run src/modal_train_ner.py --stage test  --run <tên run>              (đánh giá trên test)
  modal run src/modal_train_ner.py --stage test  --run <tên run> --split val  (dự đoán val để phân tích lỗi)
  modal run src/modal_train_ner.py --stage fetch --run <tên run>              (tải lại metrics về máy)
  modal run src/modal_train_ner.py --stage predict [--run <tên run>] [--limit N]
                                   (dự đoán 28.746 bài silver bằng checkpoint đã chọn; bài > 2.048 token
                                    -> cửa sổ trượt; kết quả results/<model>/<run>/silver_predictions.jsonl,
                                    so với gold: python src/compare_silver_gold.py)
  modal run src/modal_train_ner.py --stage cv [--folds 4] [--epochs 6]       (cross-validation BamiBERT trên
                                                                              train -> dự đoán ngoài mẫu để làm sạch nhãn)
Tùy chọn train: --epochs 10 --lr 0 (0 = mặc định theo model) --batch-size 0 --seed 42 --limit N (thử N bài)
Kết quả: volume "ner-runs" /<model>/<run>/{best/, train_metrics.json, test_metrics.json}
         + bản sao metrics ở results/<model>/<run>/ trên máy.

Chi phí (A100 40GB, $2.10/giờ): BamiBERT ~6-9 phút, Longformer ~18-28 phút. Mỗi model có ngân sách
thời gian (time_budget_min) -> hết giờ thì dừng, giữ checkpoint tốt nhất: tối đa ~$3.2 cho cả hai.
================================================================================
"""

import os
import sys
import json
import time
import math
import random
import hashlib
from pathlib import Path
from collections import Counter

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
os.environ["PYTHONIOENCODING"] = "utf-8"

import modal

# ------------------------------------------------------------------------------
# 1. CẤU HÌNH
# ------------------------------------------------------------------------------
LABELS = ("PER", "ORG", "LOC", "EVENT", "DOC", "PRODUCT")
BIO_LABELS = ["O"] + [f"{p}-{l}" for l in LABELS for p in ("B", "I")]
L2I = {l: i for i, l in enumerate(BIO_LABELS)}

MODELS = {
    "bamibert": {
        "hf_id": "Qualcomm-AI-Research/BamiBERT",
        "input": "units",
        "max_len": 2048,           # max_position_embeddings 2050; tokenizer không khai báo -> tự đặt
        "lr": 5e-5,
        "batch_size": 8,
        "time_budget_min": 25,
    },
    "longformer": {
        "hf_id": "bluenguyen/longformer-phobert-base-4096",
        "input": "words",
        "max_len": 4096,
        "lr": 3e-5,
        "batch_size": 8,
        "time_budget_min": 55,
    },
}
GPU = "A100-40GB"
SPLITS = ("train", "val", "test")

_ROOT = Path(__file__).resolve().parent.parent
LOCAL_DATA_DIR = _ROOT / "data" / "ner_splits"
LOCAL_RESULTS_DIR = _ROOT / "results"
DATA_MNT, RUNS_MNT = "/data", "/runs"

app = modal.App("ner-train")
hf_cache_vol = modal.Volume.from_name("huggingface-cache", create_if_missing=True)
data_vol = modal.Volume.from_name("ner-data", create_if_missing=True)
runs_vol = modal.Volume.from_name("ner-runs", create_if_missing=True)
VOLUMES = {"/root/.cache/huggingface": hf_cache_vol, DATA_MNT: data_vol, RUNS_MNT: runs_vol}

image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("torch==2.7.1", "transformers==4.57.1", "huggingface_hub[hf_transfer]", "numpy")
    .env({"HF_HUB_ENABLE_HF_TRANSFER": "1", "TOKENIZERS_PARALLELISM": "false"})
)


# ------------------------------------------------------------------------------
# 2. MÃ HÓA DỮ LIỆU
# ------------------------------------------------------------------------------
def load_split(split, limit=0):
    """split = "train"/"val"/"test" (data/ner_splits) hoặc đường dẫn tương đối trên volume, vd "mix/query/val.jsonl"."""
    arts = []
    rel = split if split.endswith(".jsonl") else f"{split}.jsonl"
    with open(f"{DATA_MNT}/{rel}", encoding="utf-8") as f:
        for line in f:
            arts.append(json.loads(line))
            if limit and len(arts) >= limit:
                break
    return arts


def parse_spec(spec):
    """'train.jsonl*1+mix/query/train.jsonl*2' -> [('train.jsonl', 1), ('mix/query/train.jsonl', 2)]"""
    out = []
    for part in spec.split("+"):
        name, _, k = part.strip().partition("*")
        out.append((name, int(k or 1)))
    return out


def encode_units(tok, art, max_len):
    """BamiBERT: đơn vị có khoảng trắng đứng trước -> " " + đơn vị (ra token "Ġ...")."""
    text = art["full_text"]
    words = [(" " if s > 0 and text[s - 1].isspace() else "") + text[s:e] for s, e in art["unit_offsets"]]
    enc = tok(words, is_split_into_words=True, truncation=True, max_length=max_len)
    labels, heads, prev = [], [], None
    for ti, w in enumerate(enc.word_ids()):
        if w is None or w == prev:
            labels.append(-100)
        else:
            labels.append(L2I[art["unit_tags"][w]])
            heads.append((ti, w))
        prev = w
    return enc["input_ids"], labels, heads


def encode_words(tok, art, max_len, cache):
    """PhoBERT: BPE theo từng từ (cách nhau bởi khoảng trắng) -> tokenize từng từ, ghép <s> ... </s>."""
    ids, labels, heads = [tok.cls_token_id], [-100], []
    for wi, (w, t) in enumerate(zip(art["words"], art["word_tags"])):
        pids = cache.get(w)
        if pids is None:
            pids = cache[w] = tok.convert_tokens_to_ids(tok.tokenize(w))
        if not pids:
            continue
        if len(ids) + len(pids) > max_len - 1:  # cắt cụt (không xảy ra với dữ liệu hiện tại)
            break
        heads.append((len(ids), wi))
        labels += [L2I[t]] + [-100] * (len(pids) - 1)
        ids += pids
    ids.append(tok.sep_token_id)
    labels.append(-100)
    return ids, labels, heads


def encode_split(model_key, tok, split, limit=0):
    cfg = MODELS[model_key]
    offsets_key = "unit_offsets" if cfg["input"] == "units" else "word_offsets"
    cache, out, truncated = {}, [], 0
    for art in load_split(split, limit):
        if cfg["input"] == "units":
            ids, labels, heads = encode_units(tok, art, cfg["max_len"])
        else:
            ids, labels, heads = encode_words(tok, art, cfg["max_len"], cache)
        truncated += len(ids) >= cfg["max_len"]
        out.append({
            "article_id": art["article_id"],
            "input_ids": ids,
            "labels": labels,
            "head_tok": [t for t, _ in heads],
            "head_off": [tuple(art[offsets_key][u]) for _, u in heads],
            "gold": [(e["start_char"], e["end_char"], e["label"]) for e in art["entities"]],
            "text": art["full_text"],
            # lát đánh giá cho bộ câu hỏi ngắn (bài báo không có các trường này)
            "casing_style": art.get("casing_style"), "ambig": art.get("ambig"),
        })
    lens = sorted(len(x["input_ids"]) for x in out)
    print(f"    {split}: {len(out)} bài, token p50={lens[len(lens) // 2]} max={lens[-1]}, bị cắt cụt: {truncated}")
    return out


# ------------------------------------------------------------------------------
# 3. CHẤM ĐIỂM THEO SPAN KÝ TỰ
# ------------------------------------------------------------------------------
def spans_from_bio(units, tags):
    """I- đứng sau O hoặc sau nhãn khác được coi như B- (cách chấm chuẩn của conlleval)."""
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


def span_metrics(pred_by_doc, gold_by_doc):
    tp, fp, fn = Counter(), Counter(), Counter()
    for pred, gold in zip(pred_by_doc, gold_by_doc):
        p, g = set(pred), set(gold)
        for s in p & g:
            tp[s[2]] += 1
        for s in p - g:
            fp[s[2]] += 1
        for s in g - p:
            fn[s[2]] += 1

    def prf(t, f_p, f_n):
        p = t / (t + f_p) if t + f_p else 0.0
        r = t / (t + f_n) if t + f_n else 0.0
        return {"precision": round(p, 4), "recall": round(r, 4),
                "f1": round(2 * p * r / (p + r), 4) if p + r else 0.0, "support": t + f_n}

    per_label = {l: prf(tp[l], fp[l], fn[l]) for l in LABELS}
    micro = prf(sum(tp.values()), sum(fp.values()), sum(fn.values()))
    return {"micro": micro, "macro_f1": round(sum(v["f1"] for v in per_label.values()) / len(LABELS), 4),
            "per_label": per_label}


# ------------------------------------------------------------------------------
# 4. MODEL
# ------------------------------------------------------------------------------
def load_tokenizer(model_key):
    from transformers import AutoTokenizer
    cfg = MODELS[model_key]
    tok = AutoTokenizer.from_pretrained(cfg["hf_id"])
    tok.model_max_length = cfg["max_len"]
    return tok


def build_model(model_key):
    import torch
    from transformers import AutoConfig, AutoModelForTokenClassification, LongformerConfig, \
        LongformerForTokenClassification
    from huggingface_hub import hf_hub_download

    cfg = MODELS[model_key]
    label_kw = {"num_labels": len(BIO_LABELS), "id2label": dict(enumerate(BIO_LABELS)), "label2id": L2I}
    if model_key == "bamibert":
        return AutoModelForTokenClassification.from_pretrained(cfg["hf_id"], **label_kw)

    # Longformer-PhoBERT: RobertaLongForMaskedLM -> LongformerForTokenClassification
    rcfg = AutoConfig.from_pretrained(cfg["hf_id"]).to_dict()
    for k in ("architectures", "model_type", "_name_or_path", "transformers_version",
              "id2label", "label2id", "num_labels"):
        rcfg.pop(k, None)
    lcfg = LongformerConfig(**rcfg, **label_kw)
    model = LongformerForTokenClassification(lcfg)
    sd = torch.load(hf_hub_download(cfg["hf_id"], "pytorch_model.bin"), map_location="cpu", weights_only=True)
    sd = {("longformer." + k[len("roberta."):] if k.startswith("roberta.") else k): v for k, v in sd.items()}
    missing, unexpected = model.load_state_dict(sd, strict=False)
    bad_missing = [k for k in missing if not k.startswith("classifier.")]
    bad_unexpected = [k for k in unexpected if not (k.startswith("lm_head.") or k.endswith("position_ids"))]
    if bad_missing or bad_unexpected:
        raise RuntimeError(f"Nạp trọng số Longformer lệch: thiếu {bad_missing[:10]}, thừa {bad_unexpected[:10]}")
    print(f"    Longformer: nạp {len(sd)} tensor; khởi tạo mới: {missing}; bỏ qua: {len(unexpected)} (lm_head)")
    return model


def batches(data, batch_size, shuffle, rng):
    """Gom bài dài gần nhau (giảm padding): xáo -> chia khối 16 batch -> sắp theo độ dài trong khối."""
    idx = list(range(len(data)))
    if shuffle:
        rng.shuffle(idx)
    mega = batch_size * 16
    out = []
    for i in range(0, len(idx), mega):
        chunk = sorted(idx[i:i + mega], key=lambda j: -len(data[j]["input_ids"]))
        out += [chunk[k:k + batch_size] for k in range(0, len(chunk), batch_size)]
    if shuffle:
        rng.shuffle(out)
    return out


def collate(items, pad_id, device):
    import torch
    n = max(len(x["input_ids"]) for x in items)
    ids = torch.full((len(items), n), pad_id, dtype=torch.long)
    labels = torch.full((len(items), n), -100, dtype=torch.long)
    mask = torch.zeros((len(items), n), dtype=torch.long)
    for i, x in enumerate(items):
        L = len(x["input_ids"])
        ids[i, :L] = torch.tensor(x["input_ids"])
        labels[i, :L] = torch.tensor(x["labels"])
        mask[i, :L] = 1
    return ids.to(device), mask.to(device), labels.to(device)


def predict_tags(model, data, pad_id, batch_size, device):
    """Nhãn BIO dự đoán tại các token `head_tok` của từng mục (thứ tự như data)."""
    import torch
    model.eval()
    tags = [None] * len(data)
    with torch.no_grad(), torch.autocast("cuda", dtype=torch.bfloat16):
        for b in batches(data, batch_size, False, None):
            ids, mask, _ = collate([data[j] for j in b], pad_id, device)
            best = model(input_ids=ids, attention_mask=mask).logits.argmax(-1).cpu().tolist()
            for j, row in zip(b, best):
                tags[j] = [BIO_LABELS[row[t]] for t in data[j]["head_tok"]]
    torch.cuda.synchronize()
    return tags


def predict(model, data, pad_id, batch_size, device):
    """Trả về danh sách span dự đoán cho từng bài (thứ tự như data) + số bài/giây."""
    t0 = time.time()
    tags = predict_tags(model, data, pad_id, batch_size, device)
    preds = [spans_from_bio(x["head_off"], t) for x, t in zip(data, tags)]
    return preds, len(data) / (time.time() - t0)


# ------------------------------------------------------------------------------
# 4b. SUY LUẬN TẦNG SILVER (bài dài -> cửa sổ trượt)
# ------------------------------------------------------------------------------
UNIT_RE = __import__("re").compile(r"\w+|[^\w\s]")  # giống prepare_ner_data.UNIT_RE
SILVER_REMOTE = "silver.jsonl"                       # {article_id, full_text} trên volume ner-data
WINDOW_OVERLAP = 512                                 # token chồng lấn giữa hai cửa sổ liên tiếp
FINAL_RUN = "20260929-1451-seed43"                   # checkpoint BamiBERT được chọn (results/final_model/)


def unit_windows(tstart, tend, budget, overlap):
    """Chia các đơn vị (đã có vị trí token bắt đầu/kết thúc) thành cửa sổ <= budget token, cắt tại
    ranh giới đơn vị, chồng lấn ~overlap token. Trả về [(a, b, c, d)]: cửa sổ gồm đơn vị [a, b),
    nhãn chỉ lấy cho đơn vị [c, d) (lõi: chia đôi vùng chồng lấn -> đơn vị nào cũng có ngữ cảnh 2 phía)."""
    from bisect import bisect_left, bisect_right
    n = len(tstart)
    wins, a = [], 0
    while True:
        b = max(bisect_right(tend, tstart[a] + budget), a + 1)
        wins.append([a, b])
        if b >= n:
            break
        a = max(bisect_left(tstart, tend[b - 1] - overlap), a + 1)
    out = []
    for k, (a, b) in enumerate(wins):
        c = a if k == 0 else (wins[k - 1][1] + a) // 2
        d = b if k == len(wins) - 1 else (b + wins[k + 1][0]) // 2
        out.append((a, b, c, d))
    return out


def encode_silver_chunk(tok, arts, max_len, overlap):
    """Mã hóa như encode_units (không cần nhãn) nhưng không cắt cụt: bài > max_len token -> nhiều cửa sổ.
    Pre-tokenized: mỗi đơn vị được BPE độc lập -> cắt dãy token tại ranh giới đơn vị vẫn đúng."""
    units_all = [[(m.start(), m.end()) for m in UNIT_RE.finditer(a["full_text"])] for a in arts]
    words_all = [[(" " if s > 0 and a["full_text"][s - 1].isspace() else "") + a["full_text"][s:e] for s, e in us]
                 for a, us in zip(arts, units_all)]
    enc = tok([w or [""] for w in words_all], is_split_into_words=True, add_special_tokens=False)
    items = []
    for i, (a, units) in enumerate(zip(arts, units_all)):
        ids, first = enc["input_ids"][i], {}
        for t, w in enumerate(enc.word_ids(i)):
            if w is not None and w not in first:
                first[w] = t
        us = [u for u in range(len(units)) if u in first]  # đơn vị có token (thực tế: tất cả)
        if not us:
            continue
        tstart = [first[u] for u in us]
        tend = tstart[1:] + [len(ids)]
        for a_, b_, c_, d_ in unit_windows(tstart, tend, max_len - 2, overlap):
            t0, t1 = tstart[a_], min(tend[b_ - 1], tstart[a_] + max_len - 2)
            input_ids = [tok.cls_token_id] + ids[t0:t1] + [tok.sep_token_id]
            items.append({"doc": i, "input_ids": input_ids, "labels": [-100] * len(input_ids),
                          "head_tok": [tstart[k] - t0 + 1 for k in range(c_, d_)],
                          "head_unit": [us[k] for k in range(c_, d_)]})
    return units_all, items


# ------------------------------------------------------------------------------
# 5. GPU WORKERS
# ------------------------------------------------------------------------------
@app.function(image=image, gpu=GPU, volumes=VOLUMES, timeout=70 * 60)
def train(model_key: str, run: str, epochs: int = 10, lr: float = 0.0, batch_size: int = 0,
          seed: int = 42, limit: int = 0, patience: int = 2, fold: int = -1, n_folds: int = 0,
          train_spec: str = "", val_spec: str = "", init_run: str = "") -> dict:
    """n_folds > 0: cross-validation trên train — train trên các phần khác `fold`, dự đoán phần `fold`
    (dự đoán "ngoài mẫu" dùng để làm sạch nhãn train; val vẫn dùng để chọn epoch).
    train_spec: trộn nhiều file + oversample, vd "train.jsonl*1+mix/query/train.jsonl*2" (mặc định: train.jsonl).
    val_spec  : nhiều tập val, vd "val.jsonl+mix/query/val.jsonl" -> chọn epoch theo TRUNG BÌNH micro-F1 các tập.
    init_run  : khởi tạo từ checkpoint /runs/<model>/<init_run>/best (chỉ đọc) thay vì trọng số pretrain."""
    import torch
    from transformers import get_linear_schedule_with_warmup, AutoModelForTokenClassification

    t_start = time.time()
    cfg = MODELS[model_key]
    lr = lr or cfg["lr"]
    batch_size = batch_size or cfg["batch_size"]
    budget_s = cfg["time_budget_min"] * 60
    random.seed(seed)
    torch.manual_seed(seed)
    rng = random.Random(seed)
    device = "cuda"
    out_dir = Path(RUNS_MNT) / model_key / run
    if (train_spec or init_run) and out_dir.exists():
        raise SystemExit(f"Thư mục run {out_dir} đã tồn tại -> không ghi đè, chọn tên run khác")
    if init_run and init_run.rstrip("/") == run:
        raise SystemExit("init_run trùng run")
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"[*] {model_key} | run {run} | GPU {torch.cuda.get_device_name()} | lr {lr} | bs {batch_size}"
          + (f" | init {init_run}" if init_run else "") + (f" | train {train_spec}" if train_spec else ""))
    tok = load_tokenizer(model_key)
    if train_spec:
        train_data = []
        for name, k in parse_spec(train_spec):
            part = encode_split(model_key, tok, name, limit)
            train_data += part * k
            print(f"    + {name} x{k} = {len(part) * k} mục")
    else:
        train_data = encode_split(model_key, tok, "train", limit)
    heldout = []
    if n_folds:
        in_fold = lambda x: int(hashlib.sha1(x["article_id"].encode()).hexdigest(), 16) % n_folds == fold
        heldout = [x for x in train_data if in_fold(x)]
        train_data = [x for x in train_data if not in_fold(x)]
        print(f"    fold {fold}/{n_folds}: train {len(train_data)} bài, giữ lại {len(heldout)} bài để dự đoán")
    val_names = [n for n, _ in parse_spec(val_spec)] if val_spec else ["val"]
    val_sets = {n: encode_split(model_key, tok, n, limit // 8 if limit else 0) for n in val_names}
    val_data = val_sets[val_names[0]]
    if init_run:
        init_dir = Path(RUNS_MNT) / model_key / init_run / "best"
        if not init_dir.exists():
            raise SystemExit(f"Không có checkpoint khởi tạo {init_dir}")
        model = AutoModelForTokenClassification.from_pretrained(init_dir).to(device)
        print(f"    khởi tạo từ {init_dir}")
    else:
        model = build_model(model_key).to(device)
    hf_cache_vol.commit()

    no_decay = ("bias", "LayerNorm.weight")
    params = [
        {"params": [p for n, p in model.named_parameters() if not any(k in n for k in no_decay)], "weight_decay": 0.01},
        {"params": [p for n, p in model.named_parameters() if any(k in n for k in no_decay)], "weight_decay": 0.0},
    ]
    opt = torch.optim.AdamW(params, lr=lr, fused=True)
    steps_per_epoch = math.ceil(len(train_data) / batch_size)
    total_steps = steps_per_epoch * epochs
    sched = get_linear_schedule_with_warmup(opt, int(0.1 * total_steps), total_steps)

    history, best_f1, best_epoch, bad_epochs, stop_reason = [], -1.0, 0, 0, "hết số epoch"
    setup_s = time.time() - t_start
    print(f"    chuẩn bị xong sau {setup_s:.0f}s; {steps_per_epoch} bước/epoch")
    for epoch in range(1, epochs + 1):
        model.train()
        t_ep, loss_sum, n_tok = time.time(), 0.0, 0
        timed_out = False
        for step, b in enumerate(batches(train_data, batch_size, True, rng), 1):
            ids, mask, labels = collate([train_data[j] for j in b], tok.pad_token_id, device)
            with torch.autocast("cuda", dtype=torch.bfloat16):
                loss = model(input_ids=ids, attention_mask=mask, labels=labels).loss
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            opt.step()
            sched.step()
            opt.zero_grad(set_to_none=True)
            loss_sum += loss.item()
            n_tok += int(mask.sum())
            if step % 100 == 0:
                print(f"    epoch {epoch} bước {step}/{steps_per_epoch} loss {loss_sum / step:.4f} "
                      f"({n_tok / (time.time() - t_ep):.0f} token/s)")
            if time.time() - t_start > budget_s:
                timed_out = True
                break
        if timed_out:
            stop_reason = f"hết ngân sách {cfg['time_budget_min']} phút giữa epoch {epoch}"
            break
        train_s = time.time() - t_ep

        per_val = {}
        for vn, vd in val_sets.items():
            preds, _ = predict(model, vd, tok.pad_token_id, batch_size * 2, device)
            per_val[vn] = span_metrics(preds, [x["gold"] for x in vd])
        m = per_val[val_names[0]]
        score = sum(v["micro"]["f1"] for v in per_val.values()) / len(per_val)
        ep = {"epoch": epoch, "train_loss": round(loss_sum / steps_per_epoch, 5), "train_seconds": round(train_s),
              "eval_seconds": round(time.time() - t_ep - train_s), "val": m, "select_score": round(score, 4)}
        if len(per_val) > 1:
            ep["val_sets"] = per_val
        history.append(ep)
        print(f"[epoch {epoch}] loss {ep['train_loss']:.4f} | val F1 {m['micro']['f1']:.4f} "
              f"(P {m['micro']['precision']:.4f} R {m['micro']['recall']:.4f}) macro {m['macro_f1']:.4f} "
              f"| {train_s:.0f}s train + {ep['eval_seconds']}s val"
              + ("".join(f" | {vn} {v['micro']['f1']:.4f}" for vn, v in per_val.items()) + f" | chọn theo {score:.4f}"
                 if len(per_val) > 1 else ""))

        if score > best_f1:
            best_f1, best_epoch, bad_epochs = score, epoch, 0
            model.save_pretrained(out_dir / "best")
            tok.save_pretrained(out_dir / "best")
        else:
            bad_epochs += 1
        metrics = {"model": model_key, "hf_id": cfg["hf_id"], "run": run, "gpu": torch.cuda.get_device_name(),
                   "hparams": {"lr": lr, "batch_size": batch_size, "epochs": epochs, "seed": seed,
                               "warmup": 0.1, "weight_decay": 0.01, "patience": patience, "limit": limit,
                               "train_spec": train_spec or "train.jsonl*1", "val_spec": val_spec or "val.jsonl",
                               "init_run": init_run or None,
                               "select": "trung bình micro-F1 các tập val" if len(val_sets) > 1 else "micro-F1 val"},
                   "train_articles": len(train_data), "val_articles": len(val_data),
                   "best_epoch": best_epoch, "best_val_micro_f1": best_f1, "history": history,
                   "peak_gpu_mem_gb": round(torch.cuda.max_memory_allocated() / 2**30, 2),
                   "setup_seconds": round(setup_s), "elapsed_seconds": round(time.time() - t_start)}
        (out_dir / "train_metrics.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2))
        runs_vol.commit()

        if bad_epochs >= patience:
            stop_reason = f"dừng sớm: val F1 không tăng {patience} epoch"
            break
        remaining = budget_s - (time.time() - t_start)
        if remaining < (time.time() - t_ep) * 1.1:
            stop_reason = f"không đủ ngân sách {cfg['time_budget_min']} phút cho epoch tiếp theo"
            break

    path = out_dir / "train_metrics.json"
    metrics = json.loads(path.read_text()) if path.exists() else {"model": model_key, "run": run, "history": []}
    metrics["stop_reason"] = stop_reason
    predictions = None
    if n_folds and (out_dir / "best").exists():
        best = AutoModelForTokenClassification.from_pretrained(out_dir / "best").to(device)
        preds, _ = predict(best, heldout, tok.pad_token_id, batch_size * 2, device)
        metrics["fold"], metrics["n_folds"] = fold, n_folds
        metrics["heldout_articles"] = len(heldout)
        metrics["heldout_metrics"] = span_metrics(preds, [x["gold"] for x in heldout])
        predictions = [{"article_id": x["article_id"], "pred": [list(sp) for sp in p]} for x, p in zip(heldout, preds)]
        with open(out_dir / "heldout_predictions.jsonl", "w", encoding="utf-8") as f:
            for r in predictions:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print(f"    fold {fold}: F1 trên phần giữ lại {metrics['heldout_metrics']['micro']['f1']:.4f}")
    metrics["elapsed_seconds"] = round(time.time() - t_start)
    path.write_text(json.dumps(metrics, ensure_ascii=False, indent=2))
    runs_vol.commit()
    if predictions is not None:
        metrics = {**metrics, "predictions": predictions}
    print(f"[XONG] {model_key}: best val micro-F1 {best_f1:.4f} ở epoch {best_epoch} | {stop_reason} "
          f"| {metrics['elapsed_seconds'] / 60:.1f} phút")
    return metrics


@app.function(image=image, timeout=80 * 60, nonpreemptible=True)
def run_jobs(jobs: list) -> list:
    """Điều phối chạy trên Modal (CPU, rẻ): spawn các job train song song rồi chờ.
    Máy local chỉ gọi MỘT hàm này -> với --detach, tắt máy giữa chừng các job vẫn chạy hết
    (Modal chỉ giữ lời gọi cuối cùng của local khi local ngắt kết nối).
    nonpreemptible: nếu container điều phối bị thu hồi (preemption), Modal chạy lại hàm với cùng input
    -> spawn lại toàn bộ job train, chạy trùng và ghi đè cùng thư mục (đã xảy ra ở run 20260929-1451).
    CPU không bị thu hồi tốn gấp 3 giá CPU, không đáng kể với hàm chỉ ngồi chờ."""
    calls = [train.spawn(**job) for job in jobs]
    return [c.get() for c in calls]


@app.function(image=image, gpu=GPU, volumes=VOLUMES, timeout=30 * 60)
def evaluate(model_key: str, run: str, split: str = "test") -> dict:
    import torch
    from transformers import AutoModelForTokenClassification

    best_dir = Path(RUNS_MNT) / model_key / run / "best"
    if not best_dir.exists():
        raise SystemExit(f"Không có checkpoint {best_dir}")
    tok = load_tokenizer(model_key)
    data = encode_split(model_key, tok, split)
    model = AutoModelForTokenClassification.from_pretrained(best_dir).to("cuda")
    batch_size = MODELS[model_key]["batch_size"] * 2
    predict(model, data[:16], tok.pad_token_id, batch_size, "cuda")  # khởi động (warm-up)
    preds, docs_per_s = predict(model, data, tok.pad_token_id, batch_size, "cuda")
    gold = [x["gold"] for x in data]

    # Trần do cách chia đơn vị: nếu model đúng 100% trên từng đơn vị thì đạt bao nhiêu
    ceiling = []
    arts = load_split(split)
    offsets_key, tags_key = (("unit_offsets", "unit_tags") if MODELS[model_key]["input"] == "units"
                             else ("word_offsets", "word_tags"))
    for a in arts:
        ceiling.append(spans_from_bio([tuple(o) for o in a[offsets_key]], a[tags_key]))

    result = {"model": model_key, "run": run, "split": split, "articles": len(data),
              "gpu": torch.cuda.get_device_name(), "docs_per_second": round(docs_per_s, 2),
              "metrics": span_metrics(preds, gold),
              "ceiling_micro_f1": span_metrics(ceiling, gold)["micro"]["f1"]}
    (best_dir.parent / f"{split}_metrics.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
    predictions = [{"article_id": x["article_id"], "pred": [list(sp) for sp in p]} for x, p in zip(data, preds)]
    with open(best_dir.parent / f"{split}_predictions.jsonl", "w", encoding="utf-8") as f:
        for r in predictions:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    runs_vol.commit()
    return {**result, "predictions": predictions}


EVAL_SETS = {"query_test": "mix/query/test.jsonl", "article_test": "test"}


def slice_metrics(data, preds):
    """Tổng + lát theo kiểu chữ (bộ câu hỏi ngắn), câu đa nghĩa, và số span dự đoán thừa trên câu âm tính."""
    gold = [x["gold"] for x in data]
    out = {"all": span_metrics(preds, gold)}
    styles = sorted({x["casing_style"] for x in data if x["casing_style"]})
    for st in styles:
        idx = [i for i, x in enumerate(data) if x["casing_style"] == st]
        out[st] = {**span_metrics([preds[i] for i in idx], [gold[i] for i in idx]), "queries": len(idx)}
    if styles:
        idx = [i for i, x in enumerate(data) if x["casing_style"] != "standard"]
        out["not_standard"] = {**span_metrics([preds[i] for i in idx], [gold[i] for i in idx]), "queries": len(idx)}
        idx = [i for i, x in enumerate(data) if x["ambig"]]
        out["ambig"] = {**span_metrics([preds[i] for i in idx], [gold[i] for i in idx]), "queries": len(idx)}
        neg = [i for i, x in enumerate(data) if not x["gold"]]
        out["negatives"] = {"queries": len(neg), "queries_with_false_positive": sum(bool(preds[i]) for i in neg),
                            "false_positive_spans": sum(len(preds[i]) for i in neg)}
        empty = sum(1 for i, x in enumerate(data) if x["gold"] and not preds[i])
        out["empty_prediction_on_entity_queries"] = empty
    return out


@app.function(image=image, gpu=GPU, volumes=VOLUMES, timeout=30 * 60)
def evaluate_sets(model_key: str, run: str, sets: list) -> dict:
    """Đánh giá checkpoint /runs/<model>/<run>/best trên nhiều tập (tên trong EVAL_SETS).
    Ghi vào /runs/<model>/query_eval/<run>/ -> KHÔNG ghi gì vào thư mục của run gốc."""
    import torch
    from transformers import AutoModelForTokenClassification

    best_dir = Path(RUNS_MNT) / model_key / run / "best"
    if not best_dir.exists():
        raise SystemExit(f"Không có checkpoint {best_dir}")
    out_dir = Path(RUNS_MNT) / model_key / "query_eval" / run
    out_dir.mkdir(parents=True, exist_ok=True)
    tok = load_tokenizer(model_key)
    model = AutoModelForTokenClassification.from_pretrained(best_dir).to("cuda")
    batch_size = MODELS[model_key]["batch_size"] * 2
    results = {}
    for name in sets:
        data = encode_split(model_key, tok, EVAL_SETS[name])
        predict(model, data[:16], tok.pad_token_id, batch_size, "cuda")  # khởi động
        preds, docs_per_s = predict(model, data, tok.pad_token_id, batch_size, "cuda")
        # độ trễ từng câu (batch 1) cho bộ câu hỏi ngắn, giống cách dùng Query NER thật
        latency_ms = None
        if name.startswith("query"):
            t0 = time.time()
            for x in data[:200]:
                predict_tags(model, [x], tok.pad_token_id, 1, "cuda")
            latency_ms = round((time.time() - t0) / min(200, len(data)) * 1000, 2)
        r = {"model": model_key, "run": run, "set": name, "items": len(data), "gpu": torch.cuda.get_device_name(),
             "docs_per_second": round(docs_per_s, 2), "latency_ms_batch1": latency_ms,
             "metrics": slice_metrics(data, preds),
             "predictions": [{"article_id": x["article_id"], "pred": [list(sp) for sp in p]}
                             for x, p in zip(data, preds)]}
        (out_dir / f"{name}.json").write_text(json.dumps({k: v for k, v in r.items() if k != "predictions"},
                                                         ensure_ascii=False, indent=2))
        with open(out_dir / f"{name}_predictions.jsonl", "w", encoding="utf-8") as f:
            for p in r["predictions"]:
                f.write(json.dumps(p, ensure_ascii=False) + "\n")
        results[name] = r
    runs_vol.commit()
    return results


@app.function(image=image, timeout=150 * 60, nonpreemptible=True)
def run_query_experiment(phase_a: list, phase_b: list, evals: list) -> dict:
    """Điều phối thí nghiệm Query NER (CPU): phase A train song song -> phase B (phụ thuộc A, vd fine-tune từ
    baseline Longformer vừa train lại) -> đánh giá song song. Lỗi của một job không làm hỏng các job khác."""
    out = {"train": [], "eval": []}

    def wait(calls):
        res = []
        for job, c in calls:
            try:
                res.append({"job": job, "metrics": c.get()})
            except Exception as ex:  # noqa: BLE001
                res.append({"job": job, "error": repr(ex)})
        return res

    out["train"] += wait([(j, train.spawn(**j)) for j in phase_a])
    failed = {r["job"]["run"] for r in out["train"] if "error" in r}
    out["train"] += wait([(j, train.spawn(**j)) for j in phase_b if j.get("init_run") not in failed])
    ok = {(r["job"]["model_key"], r["job"]["run"]) for r in out["train"] if "error" not in r}
    todo = [e for e in evals if e.get("pretrained") or (e["model_key"], e["run"]) in ok]
    for e, c in [(e, evaluate_sets.spawn(e["model_key"], e["run"], e["sets"])) for e in todo]:
        try:
            out["eval"].append({"job": e, "results": c.get()})
        except Exception as ex:  # noqa: BLE001
            out["eval"].append({"job": e, "error": repr(ex)})
    return out


@app.function(image=image, gpu=GPU, volumes=VOLUMES, timeout=40 * 60)
def predict_silver(model_key: str, run: str, chunk_articles: int = 2000, limit: int = 0) -> dict:
    """Dự đoán toàn bộ silver -> /runs/<model>/<run>/silver_predictions.jsonl ({article_id, pred, windows})."""
    import torch
    from transformers import AutoModelForTokenClassification

    t_start = time.time()
    best_dir = Path(RUNS_MNT) / model_key / run / "best"
    if not best_dir.exists():
        raise SystemExit(f"Không có checkpoint {best_dir}")
    cfg = MODELS[model_key]
    tok = load_tokenizer(model_key)
    model = AutoModelForTokenClassification.from_pretrained(best_dir).to("cuda")
    arts = load_split(Path(SILVER_REMOTE).stem, limit)
    print(f"[*] {model_key}/{run}: {len(arts)} bài silver, GPU {torch.cuda.get_device_name()}, "
          f"nạp xong sau {time.time() - t_start:.0f}s")

    out_path = best_dir.parent / "silver_predictions.jsonl"
    n_win = n_multi = n_ent = 0
    t_gpu = 0.0
    batch_size = cfg["batch_size"] * 2
    with open(out_path, "w", encoding="utf-8") as f:
        for c0 in range(0, len(arts), chunk_articles):
            chunk = arts[c0:c0 + chunk_articles]
            units_all, items = encode_silver_chunk(tok, chunk, cfg["max_len"], WINDOW_OVERLAP)
            t0 = time.time()
            tags = predict_tags(model, items, tok.pad_token_id, batch_size, "cuda")
            t_gpu += time.time() - t0
            doc_tags = [["O"] * len(us) for us in units_all]
            wins = Counter()
            for x, t in zip(items, tags):
                wins[x["doc"]] += 1
                for u, tg in zip(x["head_unit"], t):
                    doc_tags[x["doc"]][u] = tg
            for i, a in enumerate(chunk):
                pred = spans_from_bio(units_all[i], doc_tags[i])
                n_ent += len(pred)
                n_multi += wins[i] > 1
                f.write(json.dumps({"article_id": a["article_id"], "pred": [list(s) for s in pred],
                                    "windows": wins[i]}, ensure_ascii=False) + "\n")
            n_win += len(items)
            print(f"    {c0 + len(chunk)}/{len(arts)} bài | {len(items)} cửa sổ | "
                  f"{time.time() - t_start:.0f}s")
    summary = {"model": model_key, "run": run, "gpu": torch.cuda.get_device_name(), "articles": len(arts),
               "windows": n_win, "articles_multi_window": n_multi, "entities": n_ent,
               "max_len": cfg["max_len"], "window_overlap": WINDOW_OVERLAP,
               "gpu_seconds": round(t_gpu), "elapsed_seconds": round(time.time() - t_start)}
    (best_dir.parent / "silver_predict_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    runs_vol.commit()
    print(f"[XONG] {summary}")
    return summary


# ------------------------------------------------------------------------------
# 6. ENTRYPOINT
# ------------------------------------------------------------------------------
def upload_silver(limit=0):
    """Dựng full_text (ner_common.build_full_text, giống lúc gán nhãn) cho 28.746 bài silver -> ner-data."""
    import io
    sys.path.insert(0, str(_ROOT / "src"))
    from ner_common import build_full_text
    buf = io.BytesIO()
    n = 0
    for p in sorted((_ROOT / "data" / "silver").glob("*.jsonl")):
        with open(p, encoding="utf-8") as f:
            for line in f:
                a = json.loads(line)
                row = {"article_id": a["article_id"], "full_text": build_full_text(a)}
                buf.write((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"))
                n += 1
    remote = {e.path.lstrip("/"): e.size for e in data_vol.listdir("/")}
    if remote.get(SILVER_REMOTE) == buf.tell():
        print(f"[*] {SILVER_REMOTE} trên volume ner-data đã khớp ({n} bài).")
        return n
    print(f"[*] Tải {n} bài silver ({buf.tell() / 2**20:.0f} MB) lên volume ner-data ...")
    buf.seek(0)
    with data_vol.batch_upload(force=True) as batch:
        batch.put_file(buf, f"/{SILVER_REMOTE}")
    return n


def download_silver(model_key, run):
    d = LOCAL_RESULTS_DIR / model_key / run
    d.mkdir(parents=True, exist_ok=True)
    for name in ("silver_predictions.jsonl", "silver_predict_summary.json"):
        with open(d / name, "wb") as f:
            for chunk in runs_vol.read_file(f"/{model_key}/{run}/{name}"):
                f.write(chunk)
        print(f"[+] {d / name}")
def upload_data(force=False):
    remote = {e.path.lstrip("/"): e.size for e in data_vol.listdir("/")} if not force else {}
    todo = [s for s in SPLITS
            if remote.get(f"{s}.jsonl") != (LOCAL_DATA_DIR / f"{s}.jsonl").stat().st_size]
    if not todo:
        print("[*] Dữ liệu trên volume ner-data đã khớp bản local.")
        return
    print(f"[*] Tải lên volume ner-data: {todo}")
    with data_vol.batch_upload(force=True) as batch:
        for s in todo:
            batch.put_file(str(LOCAL_DATA_DIR / f"{s}.jsonl"), f"/{s}.jsonl")


LOCAL_MIX_DIR = _ROOT / "data" / "ner_mix"
MIX_FILES = {"mix/query/train.jsonl": LOCAL_MIX_DIR / "query" / "train.jsonl",
             "mix/query/val.jsonl": LOCAL_MIX_DIR / "query" / "val.jsonl",
             "mix/query/test.jsonl": LOCAL_MIX_DIR / "query" / "test.jsonl",
             "mix/replay.jsonl": LOCAL_MIX_DIR / "replay.jsonl"}
BASELINE_RUNS = {"bamibert": "20260929-1451-seed43"}  # checkpoint đã chọn (chỉ đọc)


def upload_mix():
    """data/ner_mix/* -> volume ner-data:/mix/... (thư mục con riêng, không đụng train/val/test.jsonl gốc)."""
    try:
        remote = {e.path.lstrip("/"): e.size for e in data_vol.listdir("/mix", recursive=True)}
    except Exception:  # noqa: BLE001  (chưa có thư mục /mix)
        remote = {}
    todo = {r: p for r, p in MIX_FILES.items() if remote.get(r) != p.stat().st_size}
    if not todo:
        print("[*] Dữ liệu mix trên volume ner-data đã khớp bản local.")
        return
    print(f"[*] Tải lên volume ner-data: {sorted(todo)}")
    with data_vol.batch_upload(force=True) as batch:
        for r, p in todo.items():
            batch.put_file(str(p), f"/{r}")


def query_plan(tag, models, seeds=(43,), base_trained=()):
    """Thí nghiệm Query NER: Baseline / Hướng 1 (fine-tune từ checkpoint tốt nhất) / Hướng 2 (train lại trên
    3.200 bài + câu hỏi ngắn oversample x2), cho từng model và từng seed trong `seeds` (run "<tag>-qft-seed<s>").
    Longformer không còn checkpoint gold v3 trên volume -> train lại baseline đúng cấu hình run tốt nhất
    trên val trước đây (20260929-1451-seed44: lr 3e-5, bs 8, 10 epoch, patience 2, seed 44); baseline này
    cố định (chỉ train một lần, có trong `base_trained` thì dùng lại), mọi seed Hướng 1 đều fine-tune từ nó.
    Baseline chỉ được đánh giá ở lần chạy có seed 43 (lần đầu)."""
    val_spec = "val+mix/query/val.jsonl"
    phase_a, phase_b, evals = [], [], []
    sets = ["query_test", "article_test"]
    for m in models:
        base = BASELINE_RUNS.get(m)
        base_ready = base is not None
        if base is None:
            base = f"{tag}-qbase-seed44"
            base_ready = (m, base) in base_trained
            if not base_ready:
                phase_a.append(dict(model_key=m, run=base, epochs=10, seed=44, patience=2))
        if 43 in seeds:
            evals.append(dict(model_key=m, run=base, sets=sets, role="baseline", pretrained=base_ready))
        for s in seeds:
            h1 = dict(model_key=m, run=f"{tag}-qft-seed{s}", init_run=base, epochs=6, patience=2, seed=s,
                      lr={"bamibert": 2e-5, "longformer": 1e-5}[m],
                      train_spec="mix/replay.jsonl*1+mix/query/train.jsonl*1", val_spec=val_spec)
            h2 = dict(model_key=m, run=f"{tag}-qmix-seed{s}", epochs=10, patience=2, seed=s,
                      train_spec="train*1+mix/query/train.jsonl*2", val_spec=val_spec)
            (phase_a if base_ready else phase_b).append(h1)
            phase_a.append(h2)
            evals += [dict(model_key=m, run=h1["run"], sets=sets, role="huong1_finetune", seed=s),
                      dict(model_key=m, run=h2["run"], sets=sets, role="huong2_gop", seed=s)]
    return phase_a, phase_b, evals


def save_query_results(out, tag, seed_list=(43,)):
    base = LOCAL_RESULTS_DIR / "query_v2"
    # lần đầu (seed 43) giữ tên cũ summary_<tag>.json; các seed khác -> summary_<tag>_s44-45.json (không ghi đè)
    sname = f"summary_{tag}.json" if tuple(seed_list) == (43,) else f"summary_{tag}_s{'-'.join(map(str, seed_list))}.json"
    for r in out["train"]:
        j = r["job"]
        d = base / j["model_key"] / j["run"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "train_metrics.json").write_text(json.dumps(r.get("metrics") or r, ensure_ascii=False, indent=2),
                                              encoding="utf-8")
    rows = []
    for e in out["eval"]:
        j = e["job"]
        d = base / j["model_key"] / j["run"]
        d.mkdir(parents=True, exist_ok=True)
        if "error" in e:
            print(f"[!] đánh giá {j['model_key']}/{j['run']} lỗi: {e['error']}")
            continue
        row = {"model": j["model_key"], "role": j["role"], "run": j["run"], "seed": j.get("seed")}
        for name, res in e["results"].items():
            with open(d / f"{name}_predictions.jsonl", "w", encoding="utf-8") as f:
                for p in res.pop("predictions"):
                    f.write(json.dumps(p, ensure_ascii=False) + "\n")
            (d / f"{name}.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
            row[name] = res["metrics"]
            row[f"{name}_latency_ms"] = res.get("latency_ms_batch1")
        rows.append(row)
    (base / sname).write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")

    def f1(row, s, key="all"):
        try:
            v = row[s][key]
            return f"{v['micro']['f1']:.4f}"
        except KeyError:
            return "-"
    print("\n| model | hướng | run | query F1 | macro | standard | lowercase | messy | câu âm có FP | article F1 | article macro |")
    print("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        q = r.get("query_test", {})
        neg = q.get("negatives", {})
        print(f"| {r['model']} | {r['role']} | {r['run']} | {f1(r, 'query_test')} | "
              f"{q.get('all', {}).get('macro_f1', '-')} | {f1(r, 'query_test', 'standard')} | "
              f"{f1(r, 'query_test', 'all_lowercase')} | {f1(r, 'query_test', 'messy')} | "
              f"{neg.get('queries_with_false_positive', '-')}/{neg.get('queries', '-')} | {f1(r, 'article_test')} | "
              f"{r.get('article_test', {}).get('all', {}).get('macro_f1', '-')} |")
    print(f"\n[+] {base / sname}")


def save_local(metrics, name):
    d = LOCAL_RESULTS_DIR / metrics["model"] / metrics["run"]
    d.mkdir(parents=True, exist_ok=True)
    metrics = dict(metrics)
    predictions = metrics.pop("predictions", None)
    if predictions is not None:  # dự đoán (span ký tự) từng bài -> phân tích lỗi
        with open(d / name.replace("_metrics.json", "_predictions.jsonl"), "w", encoding="utf-8") as f:
            for r in predictions:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    (d / name).write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    return d / name


def print_test(r):
    m = r["metrics"]
    print(f"\n== {r['model']} / {r['split']} ({r['articles']} bài, {r['docs_per_second']} bài/s trên {r['gpu']})")
    print(f"   micro P {m['micro']['precision']:.4f}  R {m['micro']['recall']:.4f}  F1 {m['micro']['f1']:.4f}"
          f" | macro-F1 {m['macro_f1']:.4f} | trần {r['ceiling_micro_f1']:.4f}")
    for l, v in m["per_label"].items():
        print(f"   {l:8s} P {v['precision']:.4f} R {v['recall']:.4f} F1 {v['f1']:.4f} (n={v['support']})")


@app.local_entrypoint()
def main(stage: str = "train", model: str = "all", run: str = "", epochs: int = 10, lr: float = 0.0,
         batch_size: int = 0, seed: int = 42, limit: int = 0, split: str = "test", folds: int = 4,
         seeds: str = "", tag: str = "", dry: bool = False):
    keys = list(MODELS) if model == "all" else [model]
    if any(k not in MODELS for k in keys):
        raise SystemExit(f"--model phải là 'all' hoặc một trong {list(MODELS)}")
    t0 = time.time()

    if stage == "upload":
        upload_data(force=True)
    elif stage == "train":
        upload_data()
        run = run or time.strftime("%Y%m%d-%H%M") + (f"-limit{limit}" if limit else "")
        # --seeds 43,44: mỗi seed một run riêng "<run>-seed<s>" (tránh ghi đè cùng thư mục)
        seed_list = [int(x) for x in seeds.split(",")] if seeds else [seed]
        runs = {sd: (f"{run}-seed{sd}" if seeds else run) for sd in seed_list}
        pairs = [(k, sd) for sd in seed_list for k in keys]
        print(f"[*] Train {keys} x seed {seed_list} song song trên {len(pairs)} x {GPU}: {sorted(set(runs.values()))}")
        jobs = [dict(model_key=k, run=runs[sd], epochs=epochs, lr=lr, batch_size=batch_size, seed=sd, limit=limit)
                for k, sd in pairs]
        for (k, sd), m in zip(pairs, run_jobs.remote(jobs)):
            print(f"[+] {k} seed {sd}: best val micro-F1 {m.get('best_val_micro_f1')} (epoch {m.get('best_epoch')}), "
                  f"{m.get('stop_reason')}, {m['elapsed_seconds'] / 60:.1f} phút -> {save_local(m, 'train_metrics.json')}")
        for r in sorted(set(runs.values())):
            print(f"[*] Đánh giá test khi đã chốt: modal run src/modal_train_ner.py --stage test --run {r}")
    elif stage == "cv":
        # cross-validation trên train (mặc định chỉ BamiBERT: nhanh, rẻ) -> dự đoán ngoài mẫu cho làm sạch nhãn
        upload_data()
        cv_keys = ["bamibert"] if model == "all" else keys
        run = run or "cv-" + time.strftime("%Y%m%d-%H%M")
        print(f"[*] Cross-validation {folds} phần, run {run}: {cv_keys} ({folds} GPU song song mỗi model)")
        pairs = [(k, f) for k in cv_keys for f in range(folds)]
        jobs = [dict(model_key=k, run=f"{run}/fold{f}", epochs=epochs, lr=lr, batch_size=batch_size, seed=seed,
                     limit=limit, patience=2, fold=f, n_folds=folds) for k, f in pairs]
        oof = {k: [] for k in cv_keys}
        for (k, f), m in zip(pairs, run_jobs.remote(jobs)):
            oof[k] += m.pop("predictions", [])
            save_local(m, "train_metrics.json")
            print(f"[+] {k} fold {f}: best val F1 {m.get('best_val_micro_f1')} (epoch {m.get('best_epoch')}), "
                  f"F1 phần giữ lại {m.get('heldout_metrics', {}).get('micro', {}).get('f1')}, "
                  f"{m['elapsed_seconds'] / 60:.1f} phút")
        for k, rows in oof.items():
            d = LOCAL_RESULTS_DIR / k / run
            d.mkdir(parents=True, exist_ok=True)
            with open(d / "train_oof_predictions.jsonl", "w", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            print(f"[+] {len(rows)} bài train có dự đoán ngoài mẫu -> {d / 'train_oof_predictions.jsonl'}")
    elif stage == "test":
        if not run:
            raise SystemExit("--run là bắt buộc (tên run lúc train)")
        upload_data()  # đánh giá trên đúng dữ liệu local hiện tại (vd sau khi tạo lại từ gold v3)
        calls = {k: evaluate.spawn(k, run, split) for k in keys}
        for k, c in calls.items():
            r = c.get()
            print_test(r)
            save_local(r, f"{split}_metrics.json")
    elif stage == "predict":
        # dự đoán toàn bộ silver bằng checkpoint đã chọn -> so với gold: python src/compare_silver_gold.py
        pk = "bamibert" if model == "all" else keys[0]
        run = run or FINAL_RUN
        upload_silver()
        s = predict_silver.remote(pk, run, limit=limit)
        print(f"[+] {s['articles']} bài, {s['windows']} cửa sổ ({s['articles_multi_window']} bài > "
              f"{s['max_len']} token), {s['entities']} thực thể | GPU {s['gpu_seconds']}s, tổng {s['elapsed_seconds']}s")
        download_silver(pk, run)
        print(f"[*] So với gold 4.000 bài: python src/compare_silver_gold.py --run {run}")
    elif stage == "query":
        # Query NER: Baseline / Hướng 1 / Hướng 2 cho các model trong --model (mặc định cả hai)
        tag = tag or time.strftime("%Y%m%d")
        seed_list = tuple(int(x) for x in seeds.split(",")) if seeds else (43,)
        existing_by_model = {k: {e.path.rstrip("/").split("/")[-1] for e in runs_vol.listdir(f"/{k}")} for k in keys}
        base_trained = {(k, r) for k, rs in existing_by_model.items() for r in rs}
        phase_a, phase_b, evals = query_plan(tag, keys, seed_list, base_trained)
        print(f"[*] Seed: {seed_list}")
        print(f"[*] Phase A (song song, {len(phase_a)} GPU):")
        for j in phase_a:
            print("     ", j)
        print(f"[*] Phase B (sau khi A xong, {len(phase_b)} GPU):")
        for j in phase_b:
            print("     ", j)
        print(f"[*] Đánh giá ({len(evals)} job): " + ", ".join(f"{e['model_key']}/{e['run']}" for e in evals))
        # không ghi đè run đã có (nhất là 20260929-1451-seed43)
        for j in phase_a + phase_b:
            if j["run"] in existing_by_model[j["model_key"]]:
                raise SystemExit(f"Run {j['model_key']}/{j['run']} đã tồn tại trên volume -> đổi --tag / --seeds")
        if dry:
            print("[*] --dry: chỉ in kế hoạch, không chạy.")
            return
        upload_data()
        upload_mix()
        out = run_query_experiment.remote(phase_a, phase_b, evals)
        for r in out["train"]:
            j, m = r["job"], r.get("metrics") or {}
            print(f"[+] train {j['model_key']}/{j['run']}: " + (f"LỖI {r['error']}" if "error" in r else
                  f"best {m.get('best_val_micro_f1')} (epoch {m.get('best_epoch')}), {m.get('stop_reason')}, "
                  f"{m.get('elapsed_seconds', 0) / 60:.1f} phút"))
        save_query_results(out, tag, seed_list)
    elif stage == "qfetch":
        # tải lại kết quả thí nghiệm query (khi máy local đã ngắt kết nối lúc chạy --detach)
        tag = tag or time.strftime("%Y%m%d")
        seed_list = tuple(int(x) for x in seeds.split(",")) if seeds else (43,)
        phase_a, phase_b, evals = query_plan(tag, keys, seed_list)

        def read(path):
            return json.loads(b"".join(runs_vol.read_file(path)))
        out = {"train": [], "eval": []}
        for j in phase_a + phase_b:
            try:
                out["train"].append({"job": j, "metrics": read(f"/{j['model_key']}/{j['run']}/train_metrics.json")})
            except Exception as ex:  # noqa: BLE001
                out["train"].append({"job": j, "error": repr(ex)})
        for e in evals:
            try:
                res = {}
                for name in e["sets"]:
                    p = f"/{e['model_key']}/query_eval/{e['run']}/{name}"
                    r = read(p + ".json")
                    r["predictions"] = [json.loads(x) for x in
                                        b"".join(runs_vol.read_file(p + "_predictions.jsonl")).decode().splitlines()]
                    res[name] = r
                out["eval"].append({"job": e, "results": res})
            except Exception as ex:  # noqa: BLE001
                out["eval"].append({"job": e, "error": repr(ex)})
        save_query_results(out, tag, seed_list)
    elif stage == "fetch":
        if not run:
            raise SystemExit("--run là bắt buộc")
        for k in keys:
            for name in ("train_metrics.json", "test_metrics.json", "val_metrics.json"):
                try:
                    raw = b"".join(runs_vol.read_file(f"/{k}/{run}/{name}"))
                except Exception:
                    continue
                print(f"[+] {save_local(json.loads(raw), name)}")
    else:
        raise SystemExit("--stage phải là 'train', 'cv', 'test', 'query', 'qfetch', 'predict', 'fetch' hoặc 'upload'")
    print(f"[HOÀN TẤT] {stage} sau {(time.time() - t0) / 60:.1f} phút.")
