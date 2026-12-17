# Giao thức và kiểm chứng thực tế

## Khảo sát đầu vào

Thí nghiệm nằm trong `experiments/news_event_streaming/` của `Ranking-Event-Detection`. Repo có notebook tinh chỉnh BKAI trong `training/finetune_bkai_kaggle.ipynb` và cấu hình phân cụm cũ trong `configs/clustering.yaml`. Replay dùng chung checkpoint lưu trên đĩa. Cache của demo có 14.742 vector và dùng quy tắc dựng văn bản khác nên pipeline tạo cache riêng.

| File Silver | Bài hợp lệ |
|---|---:|
| `silver/silver_baochinhphu.jsonl` | 4.477 |
| `silver/silver_dantri.jsonl` | 1.727 |
| `silver/silver_nhandan.jsonl` | 4.517 |
| `silver/silver_qdnd.jsonl` | 4.363 |
| Tổng | **15.084** |

`inspect-data` ghi 0 dòng lỗi, 0 ID trùng, 272 bài thiếu body, 2.235 bài thiếu tác giả. Tất cả có title, sapo và offset `+07:00`. Bài đầu `2023-01-12 10:38:00`, bài cuối `2026-09-19 14:48:00`, giờ Việt Nam. Bộ Silver có thêm 342 bài so với `clean_silver/silver_demo.jsonl`. Log làm sạch đánh dấu các bài này vì thân bài ngắn, còn title và sapo vẫn dùng được cho thí nghiệm. Khảo sát trong workspace không tìm thấy bản 40.000+ bài. Các JSONL từ xa hay nguồn crawling khác không được đưa vào corpus.

Checkpoint `data/models/bkai_ft_v1_s44/` (trước ở `embedding_model/st_model/`) là `embedding_v1_NguyenDinhHieu`, fine-tune CoSENT trên `bkai-foundation-models/vietnamese-bi-encoder`. `README.md` và `PREPROCESS.md` của checkpoint đã được đối chiếu cùng `modules.json`, tokenizer và weights. Các tệp của thư mục chuẩn khớp checksum với bản xuất phẳng. Model nạp thật với `max_seq_length=256` và chiều `768`. SHA-256 của weights là `b6ca148a9d831c86a1213acd3a39bec03595772f05c64a6421114f07398ec42c`.

## Lịch chạy và chỉ số

- Nạp bài theo `(published_at UTC, article_id)` tăng dần. Đợt INIT dùng đúng 10.000 bài đầu. `t0 = 2026-08-19 17:00:27 +07:00`. Các snapshot giữ thời điểm UTC và dashboard hiện giờ Việt Nam. Replay dùng toàn bộ 5.084 bài tiếp theo.
- Bước P1 là 24 giờ với window 168 giờ. Bước P2 là 60 giờ với window 120 giờ và overlap 50%. P3 và P4 cập nhật mỗi giờ. P3 gộp bổ sung mỗi 24 giờ. Cuối warm-up và cuối corpus có thể có một kỳ ngắn để chặn đúng thời gian.
- Active khi bài cuối còn trong 168 giờ, tính cả biên. Hoạt động gộp/tách có thể đưa ID nguồn về lịch sử ngay. Pending P1 là bài có thể xét lại. Noise P2/P3 là bài chưa đủ điều kiện tại lần xét. `expired` ghi nhận bài chưa gán đã qua 168 giờ, với `last_review_at` giữ lần xét thực tế.
- Hotness cộng `2^(-(t−t_a)/24h)` cho từng bài đã xuất bản. Với `dup_group_id`, cả nhóm đóng góp một lần tại thời điểm bài sớm nhất đã được quan sát trong event. Cả bốn lưu tổng bài, khối lượng 1h/24h/7d, nguồn thật theo khoảng, mốc đầu/cuối và hotness. Corpus hiện không có `dup_group_id` nên chỉ lọc được bài trùng ID.
- Thống kê vận hành lưu số bài đã xử lý, active, cụm mới/đóng, gộp/tách, pending/noise/expired, singleton, kích cỡ active và thời gian xử lý thuật toán. Runtime dưới đây cộng các lần cập nhật theo lịch, chưa tính SQLite, mở mô hình và thời gian ngắt giữa smoke và resume.

## Kiểm thử và vận hành

Inference thật trên Python 3.11.9, PyTorch `2.11.0+cu128`, SentenceTransformers `5.7.0`, RTX 3050 Ti 4 GiB, batch 32. Đã encode **15.084 × 768** vector `float32` trong **89,761 giây**. L2 norm từ `0.9999998807907104` đến `1.0000001192092896`. Đọc lại cache mất `1,875 giây`, reuse 15.084 vector, encode mới 0. Cache có 15.084 ID riêng và SQLite `quick_check=ok`.

Mỗi run chính được giới hạn ở INIT + 3 chu kỳ REPLAY trước, sau đó tiếp tục bằng `resume`. Ở điểm dừng smoke, P1 ghi 10.457 bài và 63 cụm active, P2 ghi 11.116 và 74, P3 ghi 10.036 và 222, P4 ghi 10.036 và 374. Ba chu kỳ bao phủ những khoảng khác nhau theo từng lịch cập nhật.

Lệnh `python -m pytest experiments/news_event_streaming/tests -q` trả `23 passed` (demo offline cũ đã gỡ ngày 08/12/2026). Giao diện Streamlit đã được kiểm với AppTest trên dữ liệu thật, gồm INIT, danh sách cụm, pending và Compare tại mốc cuối chung. Server cục bộ trả `200 ok` ở `/_stcore/health`. SQLite replay trả `quick_check=ok`, truy vấn lịch sử trả 0 mapping có `published_at` sau snapshot, và export CLI P2 cuối ghi được CSV (tệp đợt 1 đã xoá khi dọn).

## Kết quả trên toàn bộ Silver cục bộ

Mốc cuối chung là `2026-09-19 14:48:00 +07:00`. Cả bốn có INIT đúng 10.000 ID riêng và snapshot cuối đủ 15.084 ID riêng. Số snapshot tính cả INIT. Pending, noise, expired và kích thước cụm lớn nhất lấy ở snapshot cuối. Tổng merge/split dưới đây tính riêng giai đoạn REPLAY sau INIT.

| Phương pháp | Run ID | Snapshot | Active INIT → cuối | Pending / noise / expired | Cụm active lớn nhất | Merge / split REPLAY | INIT / REPLAY thuật toán (giây) |
|---|---|---:|---:|---:|---:|---:|---:|
| P1 | `p1-184353788c05` | 32 | 55 → 65 | 256 / 0 / 3.557 | 772 | 0 / 0 | 0,856 / 0,812 |
| P2 | `p2-16e9b4dd7d31` | 14 | 86 → 78 | 0 / 127 / 2.868 | 398 | 5 / 62 | 2,554 / 1,302 |
| P3 | `p3-dbstream-final` | 743 | 219 → 251 | 0 / 107 / 1.957 | 654 | 61 / 0 | 4,973 / 4,734 |
| P4 | `p4-5ee64d5d09c3` | 743 | 368 → 398 | 0 / 0 / 0 | 152 | 0 / 0 | 1,125 / 1,099 |

Lần chạy P3 chỉ dùng cosine tâm ở bước projection tạo một episode 4.747 bài ở INIT, chứa nhiều nội dung không cùng sự kiện. Điều kiện cosine trung bình được đưa vào config P3 trước lần chạy chính. Ở INIT chính thức, cụm lớn nhất giảm xuống 148 bài. Native DBSTREAM vẫn có cùng 253 micro, 118 macro và 708 cạnh mật độ chung tại INIT. Ở snapshot cuối, P3 ghi 245 micro, 101 macro và 1.680 cạnh. Dashboard mặc định chọn run mới nhất của từng phương pháp. Các run P3 trước đó giữ ID riêng để có thể truy lại.

## Giới hạn cần đánh giá

- Output chỉ cho biết hành vi trên corpus cục bộ. Dữ liệu có độ dày khác nhau theo thời gian và nguồn. Nhóm chưa có nhãn sự kiện độc lập cho bốn run, nên bảng vận hành không xếp hạng chất lượng.
- Thời gian được mô phỏng từ `published_at`. Khi đánh giá ingestion online thật, cần mốc lúc hệ thống thấy bài để mô phỏng đến muộn. Lịch sử tiếp nhận không có trong các file đầu vào này.
- Cụm có bài mới đều đặn có thể trải dài và gộp những chủ đề lặp như bản tin giá vàng, chính sách hoặc diễn biến ngoại giao. Cụm P3 `p3-0001797` có 654 bài lịch sử, 60 bài trong 7 ngày cuối và trộn các sự kiện riêng như một chuyến thăm Mông Cổ, đón tổng thống Myanmar và các quyết định bổ nhiệm đại sứ. Có thể xem cụm này bằng tìm kiếm trong run `p3-dbstream-final`, snapshot `#742`. Tiêu đề hiển thị là tiêu đề bài đại diện.
- Đối chiếu tại cùng mốc dùng snapshot gần nhất không vượt mốc. Cửa sổ 60 giờ của P2 dẫn đến độ trễ hiển thị có thể lớn hơn P3/P4 dù tất cả xử lý cùng corpus cuối kỳ.

## Vị trí tệp

Các tệp mới, tính từ `experiments/news_event_streaming/`:

```text
README.md  requirements.in  __init__.py  __main__.py
data.py  replay.py  hotness.py  storage.py  dashboard.py
configs/
  common.yaml  p1_ustory.yaml  p2_newslens.yaml  p3_dbstream.yaml  p4_cambi.yaml
methods/
  base.py  ustory.py  newslens.py  dbstream.py  cambi.py
docs/
  paper_mapping.md  adaptations.md  algorithm_details.md  experiment_protocol.md
tests/
  test_data.py  test_methods.py  test_replay.py  test_dashboard.py
```

Snapshot SQLite, cache và CSV nằm dưới `outputs/news_event_streaming/`, được quy tắc `outputs/` hiện có bỏ qua trong Git.
