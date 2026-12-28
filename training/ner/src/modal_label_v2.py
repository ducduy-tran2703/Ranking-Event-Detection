"""
================================================================================
GÁN NHÃN NER v2 BẰNG 2 LLM + TRỌNG TÀI TRÊN MODAL (vLLM)
================================================================================
Khác biệt so với v1 (modal_label_vllm.py):
1. Prompt = NER_GUIDELINE.md (luật rõ ràng + bảng phân xử) + few-shot.
2. Chia bài thành đoạn ~180 từ -> model không phải "nhớ" toàn bộ bài -> recall cao hơn.
3. Model chép lại đoạn văn và chèn thẻ <LABEL>...</LABEL> -> nhãn theo TỪNG LẦN XUẤT HIỆN.
4. Hai model khác họ gán độc lập (Qwen2.5-72B, Llama-3.3-70B); chỗ bất đồng do model thứ ba
   (Gemma-4-31B, thứ tự phương án được xáo) chọn A/B/C.

Quy trình (mỗi bước tự resume nếu bị ngắt):
  modal run src/modal_label_v2.py --stage smoke --model gemma4   (kiểm tra image/tokenizer trên CPU)
  modal run src/modal_label_v2.py --stage tag   --model qwen72  [--test 100]
  modal run src/modal_label_v2.py --stage tag   --model llama70 [--test 100]
  modal run src/modal_label_v2.py --stage judge [--test 100] [--max-lots 1]
  python src/build_gold_v2.py                                   [--test 100]
  python src/evaluate_ner_quality.py data/labeling_v1/ner_gold_cleaned.jsonl data/labeling_v2/ner_gold_v2.jsonl --pair qwen72 llama70

--test N: chỉ chạy N bài lấy mẫu phân tầng theo chuyên mục (cố định seed) để thử trước.
================================================================================
"""

import os
import sys
import json
import time
import random
from pathlib import Path
from collections import defaultdict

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
# Hai model KHÁC HỌ để lỗi ít tương quan; cả hai không bị gated trên HuggingFace.
MODELS = {
    "qwen72": {"id": "Qwen/Qwen2.5-72B-Instruct-AWQ", "gpu": "H100"},
    "llama70": {"id": "casperhansen/llama-3.3-70b-instruct-awq", "gpu": "H100"},
    # Trọng tài độc lập (khác họ cả 2 người gán), Apache-2.0, cần vLLM mới (image riêng).
    # Bản QAT 4-bit của Google (23GB): bản bf16 chiếm 59GB trên H100, KV cache chỉ còn ~10k token -> quá chậm.
    "gemma4": {"id": "google/gemma-4-31B-it-qat-w4a16-ct", "gpu": "H100", "engine": "gemma"},
}
JUDGE_MODEL = "gemma4"
VOTERS = ("qwen72", "llama70")

# Tính theo vị trí file (giống ner_common.SAMPLE_FILE / V2_DIR). Không import ner_common ở đầu file
# vì module này cũng được nạp trong container Modal, nơi không có ner_common.
_ROOT = Path(__file__).resolve().parent.parent
INPUT_FILE = _ROOT / "data" / "sample" / "ner_sample_4000.jsonl"
OUT_DIR = _ROOT / "data" / "labeling_v2"

APP_NAME = "ner-vllm-labeling-v2"
app = modal.App(APP_NAME)
hf_cache_vol = modal.Volume.from_name("huggingface-cache", create_if_missing=True)

vllm_image = (
    modal.Image.from_registry("nvidia/cuda:12.8.0-devel-ubuntu22.04", add_python="3.12")
    # transformers 5.x bỏ thuộc tính all_special_tokens_extended mà vLLM 0.10 cần -> ghim 4.56
    .pip_install("vllm==0.10.1.1", "transformers==4.56.2", "huggingface_hub[hf_transfer]")
    .env({"HF_HUB_ENABLE_HF_TRANSFER": "1"})
)

# Gemma 4 cần vLLM >= 0.30 (torch 2.13, transformers 5.x) -> dùng image chính thức của vLLM,
# tách hẳn khỏi image của 2 người gán để không ảnh hưởng kết quả đã chạy.
gemma_image = modal.Image.from_registry(
    "vllm/vllm-openai:v0.30.0",
    # image chỉ có "python3" -> Modal không nhận ra phiên bản Python nếu thiếu lệnh "python"
    setup_dockerfile_commands=['RUN ln -sf "$(command -v python3)" /usr/local/bin/python'],
).entrypoint([])


def tag_path(model_key):
    return OUT_DIR / f"tags_{model_key}.jsonl"


JUDGE_FILE = OUT_DIR / "judge_decisions.jsonl"


# ------------------------------------------------------------------------------
# 2. GPU WORKER
# ------------------------------------------------------------------------------
@app.function(image=vllm_image, volumes={"/root/.cache/huggingface": hf_cache_vol}, timeout=3600)
def download_model_to_volume(model_id: str):
    from huggingface_hub import snapshot_download
    t0 = time.time()
    snapshot_download(repo_id=model_id)
    hf_cache_vol.commit()
    print(f"[+] {model_id} sẵn sàng trong volume ({time.time() - t0:.0f}s)")


@app.function(image=vllm_image, volumes={"/root/.cache/huggingface": hf_cache_vol}, timeout=1800)
def smoke_test(model_id: str, messages: list) -> dict:
    """Chạy trên CPU (rẻ): kiểm tra image + tokenizer + chat template trước khi thuê GPU."""
    import vllm
    import transformers
    from vllm.transformers_utils.tokenizer import get_tokenizer
    tok = get_tokenizer(model_id)
    ids = tok.apply_chat_template(messages, add_generation_prompt=True, tokenize=True)
    return {"vllm": vllm.__version__, "transformers": transformers.__version__, "prompt_tokens": len(ids)}


@app.cls(
    image=vllm_image,
    gpu="H100",
    volumes={"/root/.cache/huggingface": hf_cache_vol},
    timeout=3600,
    scaledown_window=120,
)
class Labeler:
    model_id: str = modal.parameter()

    @modal.enter()
    def setup(self):
        from vllm import LLM
        print(f"[*] Load {self.model_id} ...")
        self.llm = LLM(
            model=self.model_id,
            max_model_len=16384,          # guideline ~5k token + few-shot + đoạn + output 1.5k, dư an toàn
            gpu_memory_utilization=0.92,
            enable_prefix_caching=True,   # system prompt dùng chung -> chỉ tính 1 lần
        )

    @modal.method()
    def chat(self, system: str, conversations: list, max_tokens: int) -> list:
        from vllm import SamplingParams
        params = SamplingParams(temperature=0.0, max_tokens=max_tokens)
        convs = [[{"role": "system", "content": system}] + c for c in conversations]
        outs = self.llm.chat(convs, params, use_tqdm=False)
        return [{"text": o.outputs[0].text, "finish": o.outputs[0].finish_reason} for o in outs]


@app.function(image=gemma_image, volumes={"/root/.cache/huggingface": hf_cache_vol}, timeout=1800)
def smoke_test_gemma(model_id: str, messages: list) -> dict:
    """Như smoke_test nhưng trên image vLLM mới; thử cả tham số tắt chế độ suy nghĩ của chat template."""
    import vllm
    import transformers
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(model_id)
    text = tok.apply_chat_template(messages, add_generation_prompt=True, tokenize=False, enable_thinking=False)
    return {"vllm": vllm.__version__, "transformers": transformers.__version__,
            "prompt_tokens": len(tok(text)["input_ids"]), "prompt_tail": text[-160:]}


@app.cls(
    image=gemma_image,
    gpu="H100",
    volumes={"/root/.cache/huggingface": hf_cache_vol},
    timeout=3600,
    scaledown_window=120,
)
class GemmaJudge:
    model_id: str = modal.parameter()

    @modal.enter()
    def setup(self):
        from vllm import LLM
        print(f"[*] Load {self.model_id} ...")
        self.llm = LLM(
            model=self.model_id,
            max_model_len=8192,                 # prompt trọng tài ~4k token, output 1 chữ cái
            gpu_memory_utilization=0.92,
            enable_prefix_caching=True,
            limit_mm_per_prompt={"image": 0},   # chỉ dùng text -> không cấp bộ nhớ cho phần xử lý ảnh
        )

    @modal.method()
    def chat(self, system: str, conversations: list, max_tokens: int) -> list:
        from vllm import SamplingParams
        params = SamplingParams(temperature=0.0, max_tokens=max_tokens)
        convs = [[{"role": "system", "content": system}] + c for c in conversations]
        outs = self.llm.chat(convs, params, use_tqdm=False, chat_template_kwargs={"enable_thinking": False})
        return [{"text": o.outputs[0].text, "finish": o.outputs[0].finish_reason} for o in outs]


def get_labeler(model_key):
    cfg = MODELS[model_key]
    cls = GemmaJudge if cfg.get("engine") == "gemma" else Labeler
    return cls.with_options(gpu=cfg["gpu"])(model_id=cfg["id"])


def remote_chat(labeler, convs, max_tokens, max_wait_s=3600):
    """
    - Gửi system prompt 1 lần/lô thay vì lặp lại trong từng hội thoại (giảm payload ~10MB -> vài trăm KB).
    - Dùng spawn + get có thử lại: lô chạy phía Modal, nếu mạng máy local chập chờn ("Connection lost")
      thì chỉ cần lấy lại kết quả, không mất phần GPU đã chạy.
    """
    if not convs:
        return []
    system = convs[0][0]["content"]
    assert all(c[0]["role"] == "system" and c[0]["content"] == system for c in convs)
    call = labeler.chat.spawn(system, [c[1:] for c in convs], max_tokens)
    t0, errors = time.time(), 0
    while True:
        try:
            return call.get(timeout=60)
        except (TimeoutError, modal.exception.TimeoutError):  # get(timeout) ném TimeoutError builtin (đã kiểm chứng)
            pass
        except Exception as err:
            # mọi lỗi mạng phía máy local (rớt kết nối, mất DNS "getaddrinfo failed"...) -> thử lấy lại kết quả
            msg = f"{type(err).__name__} {err}".lower()
            is_network = isinstance(err, (OSError, modal.exception.ConnectionError)) or any(
                k in msg for k in ("connect", "getaddrinfo", "deadline", "timed out", "network"))
            if not is_network:
                raise
            errors += 1
            print(f"    [!] Mất kết nối khi chờ kết quả ({errors}), thử lấy lại sau 15s...")
            time.sleep(15)
        if time.time() - t0 > max_wait_s:
            raise TimeoutError(f"Lô chạy quá {max_wait_s}s")


# ------------------------------------------------------------------------------
# 3. TIỆN ÍCH LOCAL
# ------------------------------------------------------------------------------
def load_articles(test):
    from ner_common import build_full_text, standardize_category
    arts = []
    with open(INPUT_FILE, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                it = json.loads(line)
                it["full_text"] = build_full_text(it)
                it["standardized_category"] = standardize_category(it.get("standardized_category") or it.get("category"))
                arts.append(it)
    if test > 0:
        by_cat = defaultdict(list)
        for a in arts:
            by_cat[a["standardized_category"]].append(a)
        rng = random.Random(42)
        per_cat = max(1, test // len(by_cat))
        arts = [a for cat in sorted(by_cat) for a in rng.sample(by_cat[cat], min(per_cat, len(by_cat[cat])))]
    return arts


def load_jsonl_by_id(path):
    """Bỏ qua dòng ghi dở (bị ngắt giữa lúc ghi) -> bài đó sẽ được làm lại khi resume."""
    out = {}
    if path.exists():
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError:
                        print(f"[!] Bỏ qua 1 dòng hỏng trong {path.name} (bị ngắt khi đang ghi)")
                        continue
                    out[obj["article_id"]] = obj
    return out


def append_jsonl(path, records):
    with open(path, "a", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


# ------------------------------------------------------------------------------
# 4. STAGE TAG: 1 model gắn thẻ toàn bộ bài
# ------------------------------------------------------------------------------
def run_tag(model_key, articles, batch_articles):
    from ner_common import build_system_prompt, build_tag_messages, chunk_article, parse_tagged_output

    out_path = tag_path(model_key)
    done = load_jsonl_by_id(out_path)
    todo = [a for a in articles if a["article_id"] not in done]
    print(f"[*] {model_key}: đã có {len(done)} bài, còn {len(todo)} bài.")
    if not todo:
        return

    system_prompt = build_system_prompt()
    download_model_to_volume.remote(MODELS[model_key]["id"])
    labeler = get_labeler(model_key)

    for b in range(0, len(todo), batch_articles):
        batch = todo[b:b + batch_articles]
        convs, index = [], []
        for a in batch:
            for s, e in chunk_article(a["full_text"]):
                convs.append(build_tag_messages(system_prompt, a.get("title", ""), a["full_text"][s:e]))
                index.append((a, s, e))

        t0 = time.time()
        try:
            outs = remote_chat(labeler, convs, 1536)
        except Exception as err:
            # thoát mã lỗi để chuỗi lệnh "&&" dừng lại, không chạy tiếp bước sau
            raise SystemExit(f"[!] Batch {b // batch_articles + 1} lỗi: {type(err).__name__}: {err}. Chạy lại lệnh để resume.")

        per_art = defaultdict(lambda: {"entities": [], "chunks": []})
        for (a, s, e), o in zip(index, outs):
            ents, st = parse_tagged_output(o["text"], a["full_text"][s:e], s)
            rec = per_art[a["article_id"]]
            rec["entities"].extend(ents)
            rec["chunks"].append({"start": s, "end": e, "finish": o["finish"], **st, "raw": o["text"]})

        records = [{"article_id": a["article_id"], "model": MODELS[model_key]["id"], **per_art[a["article_id"]]}
                   for a in batch]
        append_jsonl(out_path, records)

        chunks = [c for r in records for c in r["chunks"]]
        low_fid = sum(c["fidelity"] < 0.95 for c in chunks)
        trunc = sum(c["finish"] == "length" for c in chunks)
        unal = sum(c["unaligned"] for c in chunks)
        print(f"    batch {b // batch_articles + 1}: {len(batch)} bài / {len(chunks)} đoạn trong {time.time() - t0:.0f}s"
              f" | đoạn chép sai >5%: {low_fid} | bị cắt cụt: {trunc} | thẻ không căn được: {unal}")


# ------------------------------------------------------------------------------
# 5. STAGE JUDGE: trọng tài phân xử các cụm bất đồng
# ------------------------------------------------------------------------------
def run_judge(articles, batch_disputes, max_lots=0):
    from ner_common import (build_system_prompt, diff_annotations, build_judge_messages,
                            preprocess_votes, dispute_signature, parse_judge_answer)

    tags = {k: load_jsonl_by_id(tag_path(k)) for k in VOTERS}
    ready = [a for a in articles if all(a["article_id"] in tags[k] for k in VOTERS)]
    if len(ready) < len(articles):
        raise SystemExit(f"[!] {len(articles) - len(ready)} bài chưa được đủ 2 model gắn thẻ -> chạy xong stage tag trước.")

    done = load_jsonl_by_id(JUDGE_FILE)
    todo = [a for a in ready if a["article_id"] not in done]
    print(f"[*] Trọng tài: đã có {len(done)} bài, còn {len(todo)} bài.")
    if not todo:
        return

    system_prompt = build_system_prompt()
    download_model_to_volume.remote(MODELS[JUDGE_MODEL]["id"])
    judge = get_labeler(JUDGE_MODEL)

    # Gom các bài thành lô sao cho mỗi lô ~batch_disputes cụm bất đồng
    lot, lot_size = [], 0
    lots = []
    for a in todo:
        ft = a["full_text"]
        _, disputes = diff_annotations(preprocess_votes(ft, tags[VOTERS[0]][a["article_id"]]["entities"]),
                                       preprocess_votes(ft, tags[VOTERS[1]][a["article_id"]]["entities"]))
        lot.append((a, disputes))
        lot_size += len(disputes)
        if lot_size >= batch_disputes:
            lots.append(lot)
            lot, lot_size = [], 0
    if lot:
        lots.append(lot)

    total_disputes = sum(len(ds) for lot in lots for _, ds in lot)
    print(f"[*] {total_disputes} cụm bất đồng / {len(lots)} lô"
          + (f" -> chỉ chạy {max_lots} lô đầu (--max-lots)" if max_lots else ""))
    for i, lot in enumerate(lots, 1):
        if max_lots and i > max_lots:
            break
        convs, index = [], []
        for a, disputes in lot:
            for d_idx, d in enumerate(disputes):
                msgs, mapping = build_judge_messages(system_prompt, a["full_text"], d, seed=a["article_id"])
                convs.append(msgs)
                index.append((a["article_id"], d_idx, mapping))
        t0 = time.time()
        try:
            outs = remote_chat(judge, convs, 8)
        except Exception as err:
            raise SystemExit(f"[!] Lô {i} lỗi: {type(err).__name__}: {err}. Chạy lại lệnh để resume.")

        answers = defaultdict(dict)
        unparsed = 0
        for (aid, d_idx, mapping), o in zip(index, outs):
            answers[aid][d_idx] = {"raw": o["text"].strip(), "options": list(mapping), "mapping": mapping}
            unparsed += parse_judge_answer(o["text"], list(mapping)) is None
        records = [{"article_id": a["article_id"], "judge_model": MODELS[JUDGE_MODEL]["id"],
                    "n_disputes": len(disputes), "dispute_sig": dispute_signature(disputes),
                    "answers": [answers[a["article_id"]][k] for k in range(len(disputes))]}
                   for a, disputes in lot]
        append_jsonl(JUDGE_FILE, records)
        dt = time.time() - t0
        print(f"    lô {i}/{len(lots)}: {len(lot)} bài / {len(convs)} cụm bất đồng trong {dt:.0f}s"
              f" ({len(convs) / max(dt, 1):.1f} cụm/s, gồm cả thời gian load nếu là lô đầu)"
              f" | câu trả lời không đọc được: {unparsed}")
        if i == 1 and unparsed > 0.05 * max(1, len(convs)):
            ex = [o["text"][:80] for o in outs if parse_judge_answer(o["text"], ["A", "B", "C"]) is None][:5]
            raise SystemExit(f"[!] Trọng tài trả lời sai định dạng quá nhiều ({unparsed}/{len(convs)}), ví dụ: {ex}")


# ------------------------------------------------------------------------------
# 6. ENTRYPOINT
# ------------------------------------------------------------------------------
@app.local_entrypoint()
def main(stage: str = "tag", model: str = "qwen72", test: int = 0,
         batch_articles: int = 50, batch_disputes: int = 2000, max_lots: int = 0):
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    articles = load_articles(test)
    print(f"[*] {len(articles)} bài {'(chế độ thử, phân tầng theo chuyên mục)' if test else ''}")
    t0 = time.time()
    if stage == "tag":
        if model not in MODELS:
            raise SystemExit(f"--model phải là một trong {list(MODELS)}")
        run_tag(model, articles, batch_articles)
    elif stage == "judge":
        run_judge(articles, batch_disputes, max_lots)
    elif stage == "smoke":
        from ner_common import build_system_prompt, build_tag_messages, chunk_article
        a = articles[0]
        s, e = chunk_article(a["full_text"])[0]
        msgs = build_tag_messages(build_system_prompt(), a.get("title", ""), a["full_text"][s:e])
        keys = [model] if model in MODELS and model != "all" else list(MODELS)
        for key in keys:
            cfg = MODELS[key]
            download_model_to_volume.remote(cfg["id"])
            fn = smoke_test_gemma if cfg.get("engine") == "gemma" else smoke_test
            print(f"    {key}: {fn.remote(cfg['id'], msgs)}")
    else:
        raise SystemExit("--stage phải là 'tag', 'judge' hoặc 'smoke'")
    print(f"[HOÀN TẤT] {stage} sau {(time.time() - t0) / 60:.1f} phút.")
