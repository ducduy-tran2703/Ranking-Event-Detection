# Bàn giao: pipeline chạy liên tục (crawler → Postgres → worker → web) — 09/11/2026, cập nhật 25/12/2026

## Trạng thái

| Phần | Trạng thái |
|---|---|
| Cào 8 báo, nạp `articles` | Chạy được qua `make crawler`. 4 báo mới đã thử thật (12 bài); 4 báo cũ mới kiểm robots.txt thật |
| Worker embedding → gom cụm → đặt tên → xu hướng | Đã chạy thật trên DB chính ngày 24/12 (2.615 bài của 8 báo), khi còn gom bằng P★-sp + mast. Bản E5 + P★-agglo mới phát lại trên DB tạm, chưa chạy trên DB chính |
| Gom cụm P★-agglo + E5 | Mới 25/12, xem mục "Một lượt 30 phút" |
| Đặt tên theo độ mới, điểm t4, cào lại khi bị chặn, khởi động lại sau khi tắt, bản tin giá mỗi ngày một sự kiện | Mới 24/12, xem mục dưới |
| Web tự thấy dữ liệu mới | API tự nạp lại sau tối đa 60 giây khi `EVENTS_BACKEND=db`, kể cả khi API bật lúc DB còn trống (sửa 25/12) |
| RAG cho bài mới | **Tự đồng bộ** sau mỗi lượt cào (22/11, `feat/rag-auto-sync`): bộ lập lịch trong API chính, xem [rag.md](rag.md) mục "Đồng bộ tự động" |
| Chỉnh lịch khi đang chạy | Trang **Quản trị → Cài đặt hệ thống** (`/admin/cai-dat`, migration 011): lịch cào, đồng bộ RAG, worker sự kiện |
| Bù khoảng 20/09 → 09/11 | Không làm (đã chốt): chỉ chạy tiếp từ hiện tại |

## Chạy

Cài máy mới từ đầu (cả Windows): [huong-dan-chay.md](../huong-dan-chay.md). Dưới đây là phần tối thiểu cho worker.

Cần trong `.env`: `CRAWLER_USER_AGENT` (tên bot + liên hệ thật, không bắt đầu bằng `Mozilla/`), `DATABASE_URL`,
`EVENTS_BACKEND=db`.

Mô hình embedding E5 (1,1 GB, tải một lần) nằm trên R2, cần khoá đọc trong `.env`. Lệnh dưới dùng đoạn mã `data/temp/tai_r2.py` ở
[huong-dan-chay.md](../huong-dan-chay.md) mục 5. Thiếu mô hình thì bước `embed` báo lỗi, worker không gom gì:

```bash
uv run --group embed python data/temp/tai_r2.py models/embedding/e5_v2_s43_NguyenDinhHieu/model/ data/models/e5-v4-cosent-s43_2026-10-30
```

Mô hình đặt tên ViT5: R2 `models/naming/vit5_v1_s42_NguyenDinhHieu/model/` → `data/models/vit5-naming-s42_2026-11-03/`. Thiếu thì tên = tiêu đề
bài dẫn đầu, tự đặt lại khi có mô hình.

```bash
make db-migrate   # BẮT BUỘC sau khi lấy bản này: 014_article_terms.sql
make crawler      # terminal 1: :8002, CÀO NGAY khi bật rồi 30 phút/lần
make worker       # terminal 2: 5 phút/vòng (ARGS="--once" chạy một vòng)
make dev          # terminal 3: web
```

Theo dõi: `make ingest-status`, `GET http://127.0.0.1:8002/crawl/jobs`, bảng `worker_runs` (cột `status`, `error`, `stats`).

`make crawler` và `make worker` tự cài thư viện còn thiếu (`uv run --group embed`). Đừng chạy `make install` để cài cho chúng: lệnh đó là
`uv sync` không kèm `--group embed`, sẽ gỡ PyTorch khỏi `.venv`.

## Cài đặt động (trang Cài đặt hệ thống, 22/11/2026)

- Khối `event_worker` trong `system_settings` (model `src/eventrank/serving/worker_settings.py`): `enabled` (mặc định bật) và
  `interval_seconds` ∈ {60, 120, 300, 600, 900, 1800, 3600}. Chưa lưu lần nào → dùng `worker.interval_seconds` của
  `configs/pipeline.yaml` nguyên giá trị như trước.
- `make worker` (`--loop`) đọc lại cài đặt **mỗi vòng và mỗi 30 giây trong lúc chờ** (`loop_forever`): tạm dừng thì bỏ vòng (tiến
  trình vẫn sống, log "TẠM DỪNG" một lần); bật lại thì chạy ngay; rút chu kỳ (3600 → 60 s) không phải đợi hết chu kỳ cũ.
  `--interval` trên dòng lệnh thắng DB. `--once` luôn chạy (không xét `enabled`). Đọc DB lỗi → giữ cài đặt lần trước.
- Migration `011_system_settings.sql` là **tuỳ chọn** với worker (`OPTIONAL_MIGRATIONS`): DB chưa áp 011 thì worker vẫn chạy,
  lịch lấy từ YAML; các migration khác chưa áp vẫn bị từ chối như cũ.
- Trang web thấy worker đang chạy hay không qua khoá advisory `0x6576656E74776B72` trong `pg_locks`.
- Bộ lập lịch RAG ghi `worker_runs` step `rag_sync`: `live_stats` bỏ step này khỏi phần gom "vòng worker" của trang Dữ liệu
  máy chủ; `DbEventStore.current_version` không tính nó (không nạp lại sự kiện vô ích).

## Một lượt 30 phút diễn ra thế nào (từ 25/12/2026)

1. **Cào 8 báo.** Bỏ bài đăng quá 7 ngày, chỉ tải URL chưa từng cào. Báo chặn (403/428/429) hoặc chuyển hướng: chờ 10 phút, cào lại đúng
   một lần bằng phiên mới; vẫn chặn thì ghi `blocked`, để lượt sau. `robots.txt` cấm, hoặc báo yêu cầu chờ lâu hơn 10 phút
   (`Retry-After`): không cào lại ngay. Đổi thời gian chờ: `CRAWLER_BLOCK_RETRY_SECONDS` (0 = tắt).
2. **Đánh dấu bài gần trùng** khác báo, cách nhau ≤ 24 giờ, Jaccard cụm 5 âm tiết ≥ 0,6: ghi `articles.dup_group_id`, không bỏ bài nào.
3. **Gom cụm (P★-agglo).** Có bài mới thì gom lại mọi bài của 7 ngày gần nhất bằng average-linkage. Điểm giữa hai bài:
   `s = cos(embedding) + 0,25·cos(TF-IDF) + 0,10·exp(−Δt²/(2·12²))`, với `Δt` là số giờ giữa hai giờ đăng. Hai cụm gộp khi điểm trung bình giữa
   các bài của chúng ≥ 0,93. Sau đó khớp cụm mới với sự kiện cũ để giữ `event_id` (mục "Quy tắc đối chiếu"). Bài đã gán có thể đổi sự kiện và
   hai sự kiện có thể gộp; mọi lần đổi ghi vào `event_assignment_log`. Quá 7 ngày không có bài mới thì đóng. TF-IDF đếm trên bài của 7 ngày gần nhất.
   **Bản tin giá** (vàng, bạc, USD, xăng dầu, nhận ra bằng tiêu đề): mỗi loại, mỗi ngày một sự kiện, đóng ngay khi sang ngày hôm sau
   (số đo: `docs/ket-qua-thu-nghiem/tin_gia_hang_ngay.md`). Tắt: `price_series: false` trong `configs/clustering_pstar_agglo.yaml`.
4. **Đặt tên theo độ mới.** Trọng số bài = 2^(−số giờ so với bài mới nhất/24). Trọng số chọn tít dẫn đầu, tối đa 12 tít và 3 sapo đưa vào ViT5.
   Đặt lại tên khi số bài tăng hoặc giảm từ 1,5 lần (gom lại có thể tách một sự kiện), **hoặc** các bài thêm sau lần đặt tên trước chiếm từ nửa tổng
   trọng số. Mọi tên cũ còn trong `event_names`.
5. **Tính điểm t4** cho các mốc nửa giờ trong 6 giờ gần nhất.

Cấu hình: `configs/pipeline.yaml` (naming, trending, worker) và `configs/clustering_pstar_agglo.yaml`. Lý do chọn số:
`docs/ket-qua-thu-nghiem/chon_mo_hinh_e5_hay_mast.md` (mô hình và gom cụm), `docs/ket-qua-thu-nghiem/diem_xu_huong_t4.md` (điểm xu hướng).

**Đổi cách gom:** trỏ `worker.clustering_config` sang tệp khác và sửa `worker.closed_after_hours` cho khớp. Có sẵn
`configs/clustering_pstar_sp.yaml`: gán tuần tự bằng mast (tải công khai từ Hugging Face), bài đã gán không đổi sự kiện, hạn đóng 72 giờ.
`make cluster` và `make pipeline` (offline) vẫn dùng agglo, `configs/clustering.yaml`.

### Khởi động lại sau khi hệ thống tắt

| Hệ thống tắt | Crawler | Sự kiện cũ |
|---|---|---|
| **Dưới 3 ngày** | Cào bù đúng những ngày đã tắt | Bài mới nhất chưa quá 7 ngày thì vẫn mở và nhận tiếp bài cào bù |
| **Hơn 3 ngày** | Chỉ cào bù bài của 3 ngày gần nhất, nạp DB một lần khi đủ các báo | Đóng hết ngay vòng worker đầu tiên. Bài cào bù chỉ gom với nhau thành sự kiện mới |

Sau lượt cào bù, crawler và worker chạy định kỳ như thường. Sự kiện đã đóng vẫn còn trong DB và vẫn xem được.

- Worker nhận ra lần tắt từ giờ bài vào DB (`articles.crawled_at`): hơn `worker.downtime_hours` = 72 giờ liền không có bài nào của báo nào vào. Lúc chạy
  bình thường khoảng này chưa tới 1 giờ. Một báo bị chặn thì không tính, vì các báo khác vẫn có bài. Dừng worker mà crawler vẫn chạy cũng không tính.
- Crawler tính theo lần duyệt trọn vẹn gần nhất của từng báo, mốc là `CRAWLER_CATCH_UP_DAYS` = 3. **Đổi mốc này thì đổi cả `downtime_hours`.** Không nên cào bù dài
  hơn: càng nhiều trang phải tải thì càng dễ bị báo chặn hoặc chuyển hướng.
- Báo đã có bài nhưng chưa từng duyệt trọn vẹn lần nào cũng được cào bù 3 ngày.
- Đang phát lại Silver (`make ingest-replay`) thì không xét lần tắt, chỉ đóng theo tuổi.
- Cái giá của luật "tắt hơn 3 ngày thì đóng hết": vụ việc kéo dài qua lần tắt bị chia thành hai sự kiện, và bài đăng từ lúc tắt đến 3 ngày trước khi bật lại
  không được lấy.
- URL xếp hàng từ trước hạn nhận bài bị loại mà không tải trang. Trước đây một lượt lật trang dở dang (15/12) để lại khoảng 29.000 URL cũ;
  riêng Báo Chính phủ cần 8 giờ mới cào hết, và bài mới phải chờ phía sau.
- Vì sao không đóng ngay cả khi tắt ngắn: giả lập mất trắng một ngày của thang12_0309, gom tiếp cho F1 cao hơn đóng hết 0,008 [0,000; 0,016], riêng sự kiện từ
  2 bài cao hơn 0,027 [0,014; 0,044]; mất hai ngày: 0,005 [−0,001; 0,015] và 0,022 [0,010; 0,040]. Chưa đo được lần tắt hơn 3 ngày, vì bộ dữ liệu chỉ có 7 ngày.

### Số đo đặt tên

120 sự kiện do worker gom trên tuần 03–09/12, mỗi sự kiện ≥ 4 bài và kéo dài ≥ 12 giờ, so ghép cặp với đầu vào không ưu tiên bài mới. Không có tên
chuẩn của người, nên chỉ đo tên gần với bài nào (cosine của E5):

| Đầu vào | Cosine với bài 6 giờ cuối | Cosine với cả sự kiện | Rơi về tên dự phòng |
|---|---|---|---|
| Không ưu tiên bài mới (baseline) | 0,847 | 0,856 | 2,5 % |
| Nửa đời 12 giờ | 0,870 (+0,023 [+0,012; +0,034]) | 0,846 (−0,010 [−0,016; −0,003]) | 3,3 % |
| **Nửa đời 24 giờ** (chọn) | 0,874 (+0,027 [+0,017; +0,037]) | 0,850 (−0,005 [−0,012; +0,001]) | 4,2 % |

Tỉ lệ rơi về tên dự phòng chưa khác rõ so với baseline: +1,7 điểm phần trăm [−2,5; +5,8].

Gom mỗi 30 phút thì trung bình có 6,2 lần sinh tên mỗi lượt, nhiều nhất 22. Sự kiện ≥ 10 bài có trung bình 5,6 tên trong cả tuần. Chỉ 73 trong 2.079 lần
đặt tên là do bài đổi sự kiện. Chạy lại: `experiments/clustering_selection/naming_recent.py` (trên DB phát lại) và `check_prod_agglo.py ten`.

## Luồng dữ liệu

1. `automation/` cào, ghi `data/{bronze,silver,clean_silver}/` và `data/jobs/<job>/clean_silver/<báo>.jsonl`.
2. Khi `CRAWLER_DB_SINK=1` (`make crawler` tự đặt), `automation/db_sink.py` nạp export của job vào `articles` qua hợp đồng ingest.
   Nạp xong tạo file `<báo>.db-imported`; DB hỏng thì export còn nguyên và job sau nạp bù.
3. `src/eventrank/serving/worker.py` mỗi vòng: `embed` → `recluster` → `name` → `trend`, ghi `worker_runs`.
4. `apps/api/event_reload.py` so `worker_runs` rồi thay dữ liệu trong RAM.

## Quy tắc đối chiếu `event_id` (P★-agglo, agglo)

`reconcile` khớp cụm mới với sự kiện cũ theo Jaccard trên tập bài, một-một. Cụm không khớp → sự kiện mới. Sự kiện bị rút hết bài → `status = merged`,
`merged_into`, bookmark/theo dõi chuyển sang sự kiện nhận. Không xoá sự kiện.

## Số đo

Bộ thang12_0309 (5.734 bài của 8 báo, 03–09/12/2026), gom bằng đúng hàm của worker, đã có luật bản tin giá. CI 95 %: bootstrap 2.000 lượt theo sự kiện
nhãn, so ghép cặp.

| B-Cubed F1 | Cả bộ | Sự kiện từ 2 bài | Lượt đổi sự kiện mỗi bài, gom mỗi 30 phút |
|---|---|---|---|
| **E5 + P★-agglo** (đang dùng) | 0,883 [0,871; 0,895] | 0,885 [0,861; 0,907] | 0,14 |
| mast + P★-sp (bản 24/12) | 0,884 [0,871; 0,896] | 0,861 [0,838; 0,882] | 0 |
| Chênh lệch | −0,000 [−0,008; +0,007] | +0,024 [+0,010; +0,037] | |

E5 + P★-agglo được chọn vì trung bình F1 của ktlab và thang12_0309 cao nhất trong 10 hướng đã thử:
số đo và lý do ở `docs/ket-qua-thu-nghiem/chon_mo_hinh_e5_hay_mast.md`.

- **Nhịp gom lại** không đổi kết quả cuối: mỗi 0,5, 1 hay 3 giờ đều cho F1 0,8834. Gom mỗi 30 phút thì trong 7 ngày có 784 lượt bài đổi sự kiện và 98 lần
  gộp sự kiện; gom mỗi 3 giờ còn 592 và 67. Phát lại qua worker trên Postgres tạm, nhịp 3 giờ, cho đúng các số này.
- **Thời gian** của lệnh `--once` trên CPU i5-12500H, cửa sổ khoảng 5.650 bài, gồm cả lúc nạp mô hình: 131 bài mới 35 giây, 29 bài 20 giây, không có bài
  mới 1,5 giây. Riêng bước gom 6–7 giây. RAM đỉnh 2,1 GB.
- **Khoá sự kiện** (`lock_min_size`) để trống: đo ngày 14/09 với bkai + agglo, khoá sự kiện từ 3 bài làm F1 giảm từ 0,961 xuống 0,949.

**Giới hạn phải ghi khi báo cáo:** nhãn của thang12_0309 do Claude đề xuất, một người duyệt hai lượt. Chỉ có một tuần. Mô phỏng coi bài đến đúng giờ đăng. Điểm xu hướng vẫn chưa
có nhãn "Xem nhiều" để đánh giá.

## Cạm bẫy

- `make crawler` **cào ngay khi bật**; lượt đầu mỗi báo tới 3 trang × 10 chuyên mục, có thể mất cả giờ với giãn cách 2 giây.
- Máy 7,6 GB: worker nạp mô hình theo từng bước rồi giải phóng, nhưng bật cùng API và Vite có thể cạn RAM (gặp 09/11: swap đầy, tác vụ treo).
- `worker.closed_after_hours` (168) phải bằng `window_days` × 24 của cấu hình gom: đặt ngắn hơn thì sự kiện ghi là đã đóng trong khi vẫn nhận bài mới.
- Đồng hồ DB ở chế độ replay: `db_sink` từ chối nạp bài thật.
- DB mới chỉ có worker (chưa từng `db-import-run`) nay web vẫn đọc được: `DbEventStore` lấy phiên bản điểm và lưới mốc từ lần `trend` gần nhất.
- Đổi `trend_version`: worker bù 48 giờ mốc. Tổng điểm của sự kiện cũ hơn vẫn theo thang cũ, nên danh sách "nổi bật" lẫn hai thang một thời gian.
- VnExpress chỉ phục vụ 20 trang mỗi mục, trang 21 chuyển hướng: `PAGE_CAP` trong `automation/discovery.py`.
- `make db-import-run --replace` vẫn bị chặn khi có bookmark: dùng worker, không thay cả lớp sự kiện.
- 4 báo cũ vẫn theo redirect trong đúng domain cho phép; 4 báo mới gặp redirect là dừng cả nguồn rồi cào lại sau 10 phút. Nếu chính một bài luôn
  chuyển hướng, lỗi tính cho bài đó: sau 5 lần thì bỏ qua, không chặn cả báo mãi.
- Bài cũ hơn 7 ngày bị loại ở cả crawler (`CRAWLER_MAX_ARTICLE_AGE_DAYS`) và worker (`pending_max_age_days`): đổi thì đổi cả hai.

## Kiểm tra

```bash
uv run --group embed pytest -q tests/serving tests/clustering tests/trending tests/naming
uv run --group embed pytest -q tests -k automation
```

## Còn dở

1. RAG cho bài mới: đã có bộ lập lịch tự động (xem trên); còn chạy bù 1.540 bài chưa NER/chunk trên DB chính.
2. Trang "Mô hình" và "Hệ thống" trên web (`apps/web/src/content/{models,system}.ts`) là nội dung tĩnh, còn mô tả bkai + agglo 0,83 và công thức t2.
3. Bước `notify`: bảng và cột `notified_at` đã có, chưa có code gửi.
4. Đo độ trễ thật (giờ vào DB − giờ đăng) khi lịch 30 phút chạy liên tục; đến nay mọi phép đo coi bài đến đúng giờ đăng.
5. Mã thí nghiệm, công cụ duyệt nhãn, tài liệu số đo và các test mới của worker (`experiments/`, `Cluster/`, `docs/ket-qua-thu-nghiem/`, một phần `tests/`) chưa đưa lên
   `dev`, nên các đường dẫn tới chúng trong tài liệu và docstring chưa mở được.
