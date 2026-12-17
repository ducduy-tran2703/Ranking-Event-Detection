# Cluster/ — bộ test tháng 12/2026 cho gom cụm, đặt tên, xu hướng

Thư mục này chứa các script **chạy một lần** để dựng bộ test tháng 12 và duyệt nhãn. Code chạy liên tục
(embedding → gom cụm → đặt tên → xu hướng) nằm ở `src/eventrank/serving/worker.py` (`make worker`, xem
`docs/handoff/worker.md`). Khung phát lại để so sánh phương pháp nằm ở `experiments/news_event_streaming/`.

## Luồng

```
backfill_probe.py → backfill.py → export_window.py → draft_testset.py → (Claude đề xuất labels.csv) → review_app.py
   đo độ sâu        cào bù vào DB    xuất JSONL        nháp TF-IDF          theo R1–R6                 người duyệt
```

| Script | Làm gì | Ghi vào |
|---|---|---|
| `backfill_probe.py` | Đo mỗi báo phải đọc sâu bao nhiêu trang/URL để phủ từ mốc | `data/backfill/probe_<ngày>.json` |
| `backfill.py` | Cào bù một lần qua `automation.Pipeline`, **không sửa code crawler** | Postgres `articles`, `data/backfill/*.log` |
| `export_window.py` | Xuất bài sạch trong cửa sổ [since, until) giờ VN | `data/backfill/window_<since>_<until>.jsonl` |
| `draft_testset.py` | Nháp gom cụm TF-IDF cho một ngày (không dựa vào mô hình nào đang so) | `data/test_sets/<tên>/labels_tfidf.csv` |
| `prepare_testsets.py` | Dựng thư mục tập test VIMS / vàng 14–15/09 | `data/test_sets/<tên>/` |
| `review_app.py` | App Streamlit để duyệt cụm, đánh dấu loại (x), chấm độ đáng tin 0/1/2 | `labels_reviewed.csv`, `review_log.csv` |

## Lệnh

```bash
uv run --env-file .env --group embed python -X utf8 Cluster/backfill.py --since 2026-11-28 --dry-run
uv run --group embed python -X utf8 Cluster/export_window.py --since 2026-11-28 --until 2026-12-09
uv run --group embed python -X utf8 Cluster/draft_testset.py data/backfill/window_2026-11-28_2026-12-09.jsonl \
    --day 2026-12-06 --name thang12_0612
uv run --group embed --with streamlit streamlit run Cluster/review_app.py
```

Lệnh chạy lưới so sánh và chấm điểm: xem `docs/ket-qua-thu-nghiem-gom-cum.md` mục 4.2. Pipeline chạy liên tục, cấu hình
tạm đang dùng và việc còn dở: `docs/handoff/clust-pipeline.md`.

## Bộ test tháng 12 (trạng thái 08/12/2026)

| Ngày | Vai trò | Nhãn |
|---|---|---|
| 28/11–04/12 | Khởi động (INIT của phép phát lại) | không gán |
| 05/12 | Chỉnh ngưỡng luật nâng hạng | Claude đề xuất (`thang12_0512/labels.csv`), không duyệt |
| 06/12 | **Ngày đo** | Claude đề xuất (`thang12_0612/labels.csv`), **chờ người duyệt** |

- Cửa sổ có 6.951 bài của 7 báo. Dân Trí không có (regex sitemap của crawler không khớp tên file mới).
  Thanh Niên và VietNamNet bị chặn giữa chừng, nhóm chọn **không cào lại**, chỉ dùng số bài đã có.
- Quy tắc ranh giới sự kiện R1–R6 và thang độ đáng tin: `docs/huong-dan-gan-4-muc.md`.
- `labels.csv` là đề xuất gốc, không bao giờ bị sửa. Công duyệt nằm trong `labels_reviewed.csv`.
  Các script chấm điểm đọc `labels_reviewed.csv` nếu có, nếu không thì đọc `labels.csv`.

## Cạm bẫy

- `uv run` thiếu `--group embed` sẽ gỡ PyTorch khỏi `.venv`.
- Windows: thêm `-X utf8` (hoặc `PYTHONUTF8=1`), nếu không thì in tiếng Việt ra console sẽ lỗi cp1258.
- `backfill.py` bỏ qua báo có file `data/backfill/blocked_<báo>.json` trừ khi thêm `--allow-blocked`.
  Không dùng cờ này khi chưa biết lý do bị chặn (`AGENTS.md` mục 3).
- `draft_testset.py` và `prepare_testsets.py` từ chối ghi khi thư mục đã có `labels.csv` hoặc `labels_reviewed.csv`.
