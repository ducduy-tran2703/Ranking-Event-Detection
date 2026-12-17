# Thí nghiệm phân cụm sự kiện báo chí liên tục

Chạy từ gốc repository. Bốn phương pháp dùng chung dữ liệu Silver, checkpoint SentenceTransformer, cache vector, stream replay, hotness và lịch sử SQLite. Streamlit đọc kết quả đã lưu và không cần mô hình khi mở.

## Đầu vào và cài đặt

- Dữ liệu mặc định được tìm trong `data/lake/silver/`, loại trùng theo `article_id`. Nếu không có, dùng các tệp theo nguồn trong `data/legacy/clean_silver/` (4 báo đã làm sạch). Mọi lần chạy trong `docs/ket-qua-thu-nghiem-gom-cum.md` dùng `--dataset data/legacy/clean_silver/silver_demo.jsonl` (14.742 bài, ghép 4 tệp theo nguồn).
- Model cũ (`bkai_ft_v1_s44`) nằm ở `data/models/bkai_ft_v1_s44/`, đúng đường dẫn `configs/clustering.yaml`; hoặc truyền `--model` tới thư mục SentenceTransformer có `modules.json`, `model.safetensors` và tokenizer. Fingerprint cache không phụ thuộc đường dẫn.
- Môi trường đã kiểm là Python 3.11.9 trên Windows. Có thể dùng `.venv` của repo: `uv run --group embed --with pyvi --with streamlit --with pyarrow python -X utf8 -m ...` (thiếu `--group embed` sẽ gỡ PyTorch). Nếu cần môi trường mới, dùng venv riêng để giữ dependency của backend hiện tại.

```powershell
py -3.11 -m venv outputs/news_event_streaming/venv
$streamPy = '.\outputs\news_event_streaming\venv\Scripts\python.exe'
& $streamPy -m pip install torch==2.11.0 --index-url https://download.pytorch.org/whl/cu128
& $streamPy -m pip install -r experiments/news_event_streaming/requirements.in
```

Máy chỉ có CPU dùng chỉ mục `https://download.pytorch.org/whl/cpu` ở lệnh cài PyTorch. Nếu dùng `.venv` đã cài, đặt `$streamPy = '.\.venv\Scripts\python.exe'`.

## Kiểm tra dữ liệu và tạo embedding

```powershell
& $streamPy -X utf8 -m experiments.news_event_streaming inspect-data
& $streamPy -X utf8 -m experiments.news_event_streaming build-embeddings --limit 64
& $streamPy -X utf8 -m experiments.news_event_streaming build-embeddings
```

Cache mặc định `outputs/news_event_streaming/embeddings.sqlite3`. Khóa cache gồm fingerprint của weights, cấu hình, tokenizer, dependency và preprocessing, cùng `article_id` và hash của đầu vào. Lệnh build kiểm tra vector có sẵn, tiếp tục từ các batch đã ghi và tự chọn CUDA khi khả dụng. Tùy chọn `--batch-size` mặc định 32 và `--device auto|cpu|cuda`. Module dùng `title + ". " + sapo`, NFC, PyVi và L2 normalization như yêu cầu. Cấu hình 256 token được kiểm khi nạp model.

## Replay, resume và export

```powershell
& $streamPy -X utf8 -m experiments.news_event_streaming run --method p4 --run-id smoke-p4 --init-size 100 --article-limit 300 --max-cycles 3 --db outputs/news_event_streaming/smoke.sqlite
& $streamPy -X utf8 -m experiments.news_event_streaming run --method p1
& $streamPy -X utf8 -m experiments.news_event_streaming run --method p2
& $streamPy -X utf8 -m experiments.news_event_streaming run --method p3
& $streamPy -X utf8 -m experiments.news_event_streaming run --method p4
```

Lệnh tương đương chạy tuần tự và dùng chung cache trong một tiến trình là `run-all`. Mặc định INIT lấy 10.000 bài, replay hết corpus. `--max-cycles` giới hạn số snapshot REPLAY mới, ngoài INIT. `--article-limit` giới hạn corpus theo prefix để thử nhanh.

```powershell
& $streamPy -X utf8 -m experiments.news_event_streaming run-all
& $streamPy -X utf8 -m experiments.news_event_streaming resume --run-id smoke-p4 --db outputs/news_event_streaming/smoke.sqlite
& $streamPy -X utf8 -m experiments.news_event_streaming export --run-id smoke-p4 --cycle 0 --db outputs/news_event_streaming/smoke.sqlite --output outputs/news_event_streaming/smoke-p4-init.csv
```

Thay ngưỡng bằng `run --method p4 --set assignment_threshold=0.78` hoặc truyền `--config` để dùng YAML riêng. `--common-config` dùng cho INIT, TTL, half-life và khoảng checkpoint. Các lần chạy dùng ID riêng và lưu toàn bộ thông số đã áp dụng, fingerprint đầu vào và phiên bản dependency. Resume khôi phục state của thuật toán, phát lại đoạn giữa checkpoint và snapshot đã commit nếu có rồi ghi phần tiếp theo. Dùng `resume` với SQLite do chính thí nghiệm tạo vì checkpoint chứa trạng thái Python tuần tự hóa.

## Dashboard và kiểm thử

```powershell
& $streamPy -X utf8 -m experiments.news_event_streaming dashboard
& $streamPy -m pytest experiments/news_event_streaming/tests -q
```

Dashboard ở `http://127.0.0.1:8501`. Chỉ định `--db` nếu chạy với SQLite khác. Trong tab Compare, mốc thời gian là giờ Việt Nam và mỗi cột dùng snapshot gần nhất không muộn hơn mốc đã chọn. Tiêu đề đại diện lấy từ một bài thật trong cụm khi tạo hoặc cập nhật đại diện.

## Tài liệu

- [Đối chiếu paper và mã nguồn](docs/paper_mapping.md)
- [Các điều chỉnh và ngưỡng thử nghiệm](docs/adaptations.md)
- [Chi tiết thuật toán và lịch sử](docs/algorithm_details.md)
- [Giao thức và kết quả chạy thật](docs/experiment_protocol.md)

## Script tạo số liệu báo cáo

`scripts/` chứa script sinh cấu hình lưới ngưỡng (`make_configs*.py`), chạy lưới (`run_grid*.sh`), chấm cặp (`score_runs.py`, `paired_j2.py`, `auc_cmp*.py`), nhãn mù (`sample_v*.py`, `blind_prec.py`) và VIMS (`vims_to_silver.py`, `score_vims2.py`, `vims_compare.py`). Chạy từ gốc repo. `score_vims.py` giữ lại để đối chiếu: CI của nó SAI (đổi tên nhãn dự đoán khi lấy mẫu lại cụm vàng), dùng `score_vims2.py` + `vims_compare.py`.
