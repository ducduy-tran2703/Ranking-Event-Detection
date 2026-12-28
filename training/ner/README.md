# Huấn luyện NER độc lập (`training/ner/`)

Thư mục này chứa **riêng mã nguồn gán nhãn, chuẩn bị dữ liệu và huấn luyện NER** (6 nhãn: `PER, ORG, LOC, EVENT, DOC, PRODUCT`) cho bài báo tin tức và câu hỏi ngắn (Query NER), tách biệt hoàn toàn với mã nguồn hệ thống chính (`src/eventrank/`, `apps/`, `training/*.ipynb`).

**Không chứa dữ liệu (`.jsonl`), checkpoint hay file `.jar` trong Git.** Mọi script tự tính thư mục gốc `ROOT = training/ner/` theo vị trí file (`Path(__file__).resolve().parent.parent`), nên khi chạy chỉ cần đặt dữ liệu cục bộ vào `training/ner/data/` và VnCoreNLP vào `training/ner/tools/vncorenlp/` (đã được ignore trong `training/ner/.gitignore`).

## Cấu trúc mã nguồn

```text
training/ner/
├── README.md
├── docs/
│   └── NER_GUIDELINE.md              # Quy tắc gán nhãn v1.1 (ner_common.py đọc trực tiếp)
└── src/
    ├── ner_common.py                 # Thư viện dùng chung: nhãn, prompt, parse thẻ, luật guideline
    ├── clean_dataset.py              # Hậu xử lý span (danh xưng, ranh giới, chồng lấn)
    ├── modal_label_v2.py             # Gán nhãn trên Modal (Qwen2.5-72B + Llama-3.3-70B + Gemma-4 trọng tài)
    ├── build_gold_v2.py              # Ghép kết quả gán nhãn -> data/labeling_v2/ner_gold_v2.jsonl
    ├── evaluate_ner_quality.py       # Đánh giá chất lượng và độ đồng thuận nhãn
    ├── audit_gold_v3.py              # Quét lỗi hệ thống gold theo guideline v1.1
    ├── build_gold_v3.py              # Tạo bộ chuẩn data/labeling_v3/ner_gold_v3.jsonl
    ├── prepare_ner_data.py           # Tách từ VnCoreNLP, gán BIO, chia train/val/test theo thời gian
    ├── inspect_tokenizers.py         # Kiểm tra độ dài token / UNK / trần khôi phục span
    ├── modal_train_ner.py            # Huấn luyện, CV, đánh giá, suy luận BamiBERT & Longformer-PhoBERT trên Modal
    ├── analyze_ner_errors.py         # Phân tích lỗi dự đoán của model
    ├── compare_silver_gold.py        # So dự đoán silver với bộ gold 4.000 bài
    ├── clean_silver_ner.py           # Làm sạch nhẹ thực thể suy luận trên kho silver
    ├── build_query_dataset_v2.py     # Dựng bộ dữ liệu Query NER v2 (câu hỏi ngắn)
    ├── prepare_query_mix.py          # Chuẩn bị tập mix (query + replay) cho Query NER
    ├── summarize_query_runs.py       # Tổng hợp kết quả các run Query NER
    └── query_v2/
        └── sample_silver_briefs.py   # Lấy mẫu bài silver phục vụ tạo câu hỏi ngắn v2
```

## Chạy nhanh

Chạy từ thư mục gốc repo hoặc bên trong `training/ner/`:

```bash
# 1. Tự kiểm tra thư viện dùng chung (không cần data hay GPU)
python training/ner/src/ner_common.py --selftest

# 2. Chuẩn bị dữ liệu BIO (cần đặt ner_gold_v3.jsonl vào training/ner/data/labeling_v3/
#    và tải VnCoreNLP-1.2.jar + models/wordsegmenter/ vào training/ner/tools/vncorenlp/)
python training/ner/src/prepare_ner_data.py --gold training/ner/data/labeling_v3/ner_gold_v3.jsonl
python training/ner/src/inspect_tokenizers.py

# 3. Huấn luyện / đánh giá bài báo trên Modal (A100-40GB)
modal run --detach training/ner/src/modal_train_ner.py --stage train --model bamibert --seeds 42,43,44
modal run training/ner/src/modal_train_ner.py --stage test --run <ten_run>

# 4. Huấn luyện Query NER (câu hỏi ngắn cho RAG)
python training/ner/src/prepare_query_mix.py
modal run --detach training/ner/src/modal_train_ner.py --stage query --tag <tag>
python training/ner/src/summarize_query_runs.py --tag <tag>
```
