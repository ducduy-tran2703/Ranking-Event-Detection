# Bàn giao: pipeline gom cụm → sự kiện → xu hướng (nhánh `feat/clust-pipeline`) — 17/12/2026

Dành cho người tiếp nhận pipeline chạy liên tục và phần đánh giá gom cụm. Chi tiết worker: [`worker.md`](worker.md).
Số liệu thử nghiệm: [`../ket-qua-thu-nghiem-gom-cum.md`](../ket-qua-thu-nghiem-gom-cum.md).

## Trạng thái

| Phần | Trạng thái |
|---|---|
| Postgres rỗng → nạp lại | Theo `DB/README.md`, migration 001–011 |
| Crawler chạy liên tục | **5 báo** trong lịch. Thanh Niên và VietNamNet tạm dừng (bị chặn khi cào bù 08/12, chưa biết mã HTTP gốc). VnExpress tạm dừng từ 16/12 (trang chuyên mục bị chuyển hướng, mục "Chạy thật"). **Dân Trí sửa 17/12:** đọc được sitemap mới (tên file chữ thường, mốc 17 số trong URL); thử trên trang thật ra 166 URL trong 24 giờ. **Job chết giữa chừng** (tắt máy, giết cứng) được dựng lại file xuất khi bật crawler lần sau, bài sạch vào Postgres ở job kế tiếp của báo đó |
| Worker: embedding → gom cụm → đặt tên → xu hướng → nâng hạng | Chạy thật trên DB máy dev (mục "Chạy thật") |
| Web: bảng xu hướng chỉ gồm sự kiện đã nâng hạng | Có, khi `EVENTS_BACKEND=db` |
| Bộ test tháng 12 | 05/12: nhãn Claude, dùng chỉnh ngưỡng. 06/12: **người duyệt xong 17/12**. 03–07/12 gộp (`thang12_0307`, 8 báo kể cả Dân Trí, 3.909 bài): đề xuất của Claude, chưa duyệt |
| Lưới phát lại 24 lần (P0–P4 × 2 mô hình, nhịp 5/15/30 phút) | Chạy xong 08/12, chấm trên 06/12 ngày 17/12 |
| Chọn mô hình và phương pháp gom cụm (phần B) | **Xong trên bộ tháng 12:** giữ mô hình cũ + P0 0,83 (`ket-qua-thu-nghiem-gom-cum.md` mục 4.3) |
| Luật nâng hạng `n1` | Bật, **chưa đo**: nhóm không chấm mức đáng đưa tin (17/12) |

## Cấu hình đang chạy

Ngày 16/12/2026 nhóm chốt chạy bằng cấu hình tốt nhất theo bằng chứng lúc đó. Ngày 17/12/2026 phần B trên bộ tháng 12
(06/12, người duyệt) **xác nhận mô hình và cách gom cụm**; riêng luật nâng hạng vẫn là cấu hình tạm chưa đo.

| | Đang dùng | Căn cứ |
|---|---|---|
| Mô hình embedding | `bkai_ft_v1_s44` (mô hình cũ) | Phần A: tốt hơn hoặc ngang mô hình mới ở mọi phép đo, không phép đo nào mô hình mới tốt hơn (`ket-qua-thu-nghiem-gom-cum.md` mục 3). Vector đã có trong DB |
| Gom cụm | P0: agglo average-linkage, cửa sổ 48 giờ, ngưỡng 0,83, `reconcile` giữ `event_id` (`configs/clustering.yaml`) | Phần B (06/12): B-Cubed F1 0,935 [0,910; 0,957]; P3 − P0 = −0,000 [−0,017; +0,015], ngang nhau, P3 bỏ sót thêm 2 sự kiện nhiều báo → theo luật ghi trước giữ P0. Mô hình mới thấp hơn ở cả 8 cấu hình (P0: −0,085 [−0,117; −0,049]) |
| Luật nâng hạng | `n1`: `min_sources_eff` 3, `burst_min` 0,8338, `score_up` 6,8317, `score_down` 1,7079, `quiet_hours` 12 (`configs/pipeline.yaml` › `promotion`) | Chọn theo NDCG@10 trên 05/12 bằng `score_promotion.py` ở chế độ chỉ chỉnh ngưỡng, trên lần phát lại P0 0,83 mô hình cũ (`t12-old-p0-T83`). Bảng lưới: `docs/ket-qua-thu-nghiem/nang_hang/` |

Giới hạn của `n1`, phải ghi khi trích dẫn:

- nhãn mức đáng đưa tin của 05/12 do Claude gán, chưa người duyệt;
- **chưa đo** (17/12/2026 nhóm quyết định không chấm mức đáng đưa tin), nên chưa có số nào để báo cáo;
- `min_sources_eff`, `score_up`, `quiet_hours` chạm mép lưới;
- NDCG lấy danh sách lý tưởng từ các cụm còn bài trong 24 giờ, nên thiên về luật giữ sự kiện lâu;
- ngưỡng chọn trên phân cụm P0: phần B đổi phương pháp gom cụm thì phải chỉnh lại.

## Chạy

```bash
make db-migrate     # tới 011_promotion.sql
make crawler        # terminal 1: :8002, cào ngay khi bật rồi 30 phút/lần
make worker         # terminal 2: 5 phút/vòng
make dev            # terminal 3: web; .env phải có EVENTS_BACKEND=db để web đọc Postgres
```

- Danh sách báo của lịch cào nằm trong `data/state/schedule.json`, đổi được bằng
  `PATCH http://127.0.0.1:8002/crawl/schedule`. Thiếu file này thì crawler cào đủ 8 báo. File tạo 16/12/2026 với 6 báo, cùng
  ngày bỏ VnExpress, nên còn 5: `baochinhphu`, `nhandan`, `dantri`, `qdnd`, `tuoitre`.
- **Không thêm lại Thanh Niên, VietNamNet, VnExpress** khi chưa biết lý do bị chặn hay chuyển hướng (`AGENTS.md` mục 3).
- Tắt crawler bằng **Ctrl+C**: bài cào được chỉ được xuất và nạp Postgres ở bước dọn cuối của từng báo. Lỡ giết cứng (tắt
  máy) thì lần bật sau crawler dựng lại file xuất của job đó; bài vào Postgres ở job kế tiếp của báo, không mất.

## Bản đồ code

| Ở đâu | Làm gì |
|---|---|
| `src/eventrank/serving/worker.py` | Vòng worker; luật nâng hạng chạy trong bước `trend` (`_promote`) |
| `src/eventrank/trending/promote.py` | Luật nâng hạng có trễ hai ngưỡng (dùng chung cho worker và phần đánh giá) |
| `infra/db/migrations/011_promotion.sql` | Bảng `promotion_marks`: sự kiện đang được nâng ở mỗi mốc, kèm thứ hạng |
| `src/eventrank/serving/db_store.py` | API đọc bảng xu hướng từ `promotion_marks` khi worker bật luật |
| `Cluster/` | Script một lần để dựng bộ test tháng 12 và app duyệt nhãn (`Cluster/README.md`) |
| `experiments/news_event_streaming/` | Khung phát lại P0–P4; `scripts/run_grid_thang12.py`, `score_testset.py`, `score_promotion.py` |
| `src/eventrank/evaluation/{streaming_eval,promotion_eval,testset_review}.py` | Số đo gom cụm theo luồng, số đo nâng hạng, đọc nhãn đã duyệt |

## Việc còn phải làm, theo thứ tự

1. **Duyệt `thang12_0307`** (không bắt buộc, thêm bằng chứng): `uv run --group embed --with streamlit streamlit run
   Cluster/review_app.py`, chọn tập `thang12_0307`. Muốn chấm cả bài Dân Trí thì chạy lại lưới phát lại trên cửa sổ có Dân Trí.
2. **Luật nâng hạng `n1`:** không có nhãn mức đáng đưa tin thì không đo được. Nhóm chọn giữ bật như cấu hình tạm hay tắt
   (`promotion.enabled: false` → bảng cũ, mọi cụm ≥ 2 bài).
3. Đổi cấu hình theo kết quả. Đổi mô hình hoặc phương pháp gom cụm thì tăng `algo_version`; đổi ngưỡng nâng hạng thì đổi
   `promotion_version`.
4. Đo độ ổn định nhãn Claude (gán lại mù khoảng 100 bài) trong một phiên mới, để không nhớ nhãn cũ.
5. Lần bật crawler tới sẽ dựng lại file xuất của job `b2d4c034…` (chết 16/12): Tuổi Trẻ 564, Nhân Dân 218 bài sạch, rồi nạp
   vào Postgres ở job kế tiếp của từng báo. Kiểm bằng `make ingest-status`.

Quyết định đang treo:

- **Crawler giữ lý do bị chặn:** `automation/pipeline.py` để lỗi "paused" về sau ghi đè lỗi chặn gốc. Đề xuất sửa một dòng:
  `halted = halted or exc`.
- **VnExpress bị chuyển hướng (16/12):** trang chuyên mục `https://vnexpress.net/thoi-su/chinh-tri-p21` trả chuyển hướng ở lượt
  cào bù. Crawler tự dừng báo này, đã bỏ khỏi lịch, chưa thử lại. Đoán (chưa kiểm): lượt cào bù 8 ngày đọc sâu hơn số trang
  chuyên mục VnExpress cho xem. Người phụ trách crawler xem trước khi bật lại.
- **Crawler đọc lùi quá sâu sau nhiều ngày tắt** (Chính phủ, Nhân Dân, Tuổi Trẻ; số đo ở mục "Chạy thật"). Luật dừng hiện
  tại cần 2 trang liền nhau mà mọi link đều đã biết; sau lượt cào khởi tạo chỉ 3 trang mỗi chuyên mục thì luật này có thể không
  bao giờ kích hoạt (đoán, chưa kiểm). Mã bài trong URL Chính phủ (`102…`) và Tuổi Trẻ (`100…`) chứa ngày tạo `YYMMDD`, ví dụ
  `-102261212133711624.htm` là 12/12/2026, nhưng **ngày tạo có thể sớm hơn ngày đăng vài ngày** (mẫu thật: mã 28/08, đăng
  02/09), nên lọc theo ngày trong URL phải chừa biên rộng, nếu không sẽ bỏ sót bài mới. Nhân Dân không có ngày trong URL.
  Chưa sửa: thuộc module INGEST, cần người phụ trách chọn cách.
- **Đường dẫn R2 trong `tong-hop.md` mục 5.2 đã cũ:** mô hình ViT5 nằm ở `models/naming/vit5_v1_s42_NguyenDinhHieu/model/`,
  tập vàng 14–15/09 nằm ở `gold_clusters_NguyenDinhHieu/v1/`.
- **QĐND:** có giữ trang không có `div.article-detail` nếu có tiêu đề và sapo không. Lần lỗi trước hoá ra do máy chủ chập chờn.
- **Tên sự kiện sai năm:** `E20261208-ab36ec97` ghép số của năm này với năm khác; bộ kiểm trung thực cho qua vì cả số lẫn năm
  đều có trong bài. Luật kiểm cặp số–năm (nếu làm) cần test viết trước và đo lại.
- **Dân Trí lọc chuyên mục Thời sự:** crawler chỉ giữ bài Thời sự thuộc nhóm "chính trị" (`ggCatList`). Lượt cào bù
  03–07/12 loại 231/990 URL vì lý do này, nhiều bài là tin xã hội thật. Đây là thiết kế của crawler, chưa đổi.

Việc sau: luật cho tin định kỳ (giá vàng, tỷ giá) và thời lượng tối đa của một sự kiện; chạy dài 24–48 giờ trên máy chạy
thật; bước `notify`.

## Chạy thật 16/12/2026

Chạy trên máy dev Windows, cấu hình tạm ở trên, luật `n1` bật. Có hai phép chạy song song trên hai DB riêng. Mọi số dưới đây
là **số vận hành**: có lỗi không, mất bao lâu, bảng dài bao nhiêu. Đây không phải số chất lượng; chất lượng chờ phần B.

### Phát lại 01–04/12 trên `REPLAY_DATABASE_URL`

```bash
uv run --env-file .env --group embed python -m eventrank.ingest replay --db-env REPLAY_DATABASE_URL \
  --start 2026-12-01T00:00+07:00 --until 2026-12-04T00:00+07:00 --speed 90 --tick 5 \
  --glob data/backfill/window_2026-11-28_2026-12-09.jsonl
uv run --group embed --with pyvi python -m eventrank.serving.worker --loop --interval 10 --db-env REPLAY_DATABASE_URL
```

Chọn 01–04/12 để không đụng 05/12 (tập chỉnh ngưỡng) và 06/12 (tập đo).

Số vận hành trên `REPLAY_DATABASE_URL`, chạy 02:23–02:44 ngày 16/12/2026. Phép chạy **dừng ở 02/12 07:09 giờ phát lại**
(khoảng 31 trên 72 giờ định chạy), chưa tới 04/12.

| | Số đo |
|---|---|
| Vòng worker | 50 vòng đủ 4 bước, 0 bước lỗi (`worker_runs`) |
| `embed` | trung vị 1,4 s, p95 3,7 s, tối đa 110,5 s (vòng đầu: nạp mô hình + bài tồn) |
| `recluster` | trung vị 0,0 s, tối đa 2,0 s; cửa sổ khoảng 1.460 bài |
| `name` | trung vị 5,6 s, p95 15,1 s, tối đa 168 s (vòng đầu) |
| `trend` + nâng hạng | ≤ 0,1 s |
| Bảng xu hướng (`promotion_marks`, `n1`) | 37 mốc giờ; 66 sự kiện từng được nâng; độ dài bảng trung vị 21 (9–44) |
| Cuối phép chạy | 2.544 bài có vector, 1.677 sự kiện (386 sự kiện ≥ 2 bài) |

### DB chính, crawler thật

Đây là lượt cào bù sau 8 ngày tắt máy, job `b2d4c034…`, bắt đầu 02:17 với 6 báo.

| Báo | Tìm thấy | Đã xử lý | Sạch | Loại | Lỗi | Kết quả |
|---|---|---|---|---|---|---|
| Dân Trí | 0 | 0 | 0 | 0 | 0 | "No matching sitemap" (sửa 17/12) |
| Chính phủ | 14.340 | 0 | 0 | 0 | 0 | chưa tới lượt tải khi tiến trình dừng |
| Tuổi Trẻ | 3.297 | 600 | 564 | 36 | 0 | đọc tới trang 100 của chuyên mục; **chưa vào DB** |
| Nhân Dân | 9.748 | 296 | 218 | 61 | 17 | đọc tới trang 100 của nhiều chuyên mục; **chưa vào DB** |
| QĐND | 449 | 455 | 294 | 26 | 135 | xong, 294 bài vào DB; lỗi là trang không có `div.article-detail` |
| VnExpress | 1.395 | 0 | 0 | 0 | 0 | dừng: chuyển hướng ở `thoi-su/chinh-tri-p21` |

Tiến trình crawler dừng khoảng 02:44 mà không qua bước dọn cuối (`job.json` vẫn ghi `running`), nên bài sạch của Tuổi Trẻ và
Nhân Dân không được xuất và không vào Postgres. Từ 17/12 crawler dựng lại file xuất của job như vậy khi khởi động
(`automation/job_manager.py`, `tests/test_automation_recover_exports.py`).

**Crawler đọc lùi quá sâu.** Lúc 02:30, hàng đợi của Chính phủ có 7.627 link. Trong 5.015 link có ngày trong mã bài thì
4.999 link cũ hơn 09/12, cũ nhất từ năm 2021. Nhân Dân có 8.620 link chờ, Tuổi Trẻ 3.086. Crawler tải từng link cách nhau
2 giây, xong mới loại bài quá 7 ngày, nên riêng Chính phủ và Nhân Dân mất khoảng 5 giờ. Bài của mỗi báo chỉ vào Postgres khi
báo đó xong. Cách sửa đề xuất nằm ở mục "Quyết định đang treo".

Worker trên DB chính mới chạy hai vòng, mỗi vòng `--once`:

| Vòng | `embed` | `recluster` | `name` | `trend` |
|---|---|---|---|---|
| 08/12 21:08 (lần đầu) | 4.561 bài, 311 s | 2.866 sự kiện mới, 5,1 s | 2.866 tên (778 do ViT5), 867 s | 0,1 s, 71 sự kiện |
| 16/12 02:35 (giữa lượt cào bù) | 294 bài, 27 s | cửa sổ 1.274 bài, 228 sự kiện mới, 3 gộp, 28 bài đổi cụm, 0,5 s | 237 tên (39 do ViT5), 36 s | 0,04 s; nâng hạng 0 sự kiện |

Vòng 16/12 chạy khi phần lớn bài của lượt cào bù chưa vào DB, nên bảng nâng hạng trống. Worker chưa chạy liên tục trên DB
chính; số chạy liên tục đang có là của phép phát lại ở trên.

## Kiểm tra

```bash
uv run --group embed pytest -q tests/serving tests/trending tests/evaluation tests/cluster experiments/news_event_streaming/tests \
  tests/test_automation.py tests/test_automation_storage.py tests/test_automation_discovery_dantri.py \
  tests/test_automation_recover_exports.py
```

## Cạm bẫy

- Cạm bẫy của bảng `promotion_marks` (bật trên DB đã có lịch sử, đổi ngưỡng, worker nghỉ lâu): `worker.md` mục "Cạm bẫy".
- Web chọn mốc mặc định là mốc cuối có ít nhất `export.latest_min_candidates` (10) sự kiện trên bảng. Bật nâng hạng thì
  bảng ngắn hơn bảng cũ, nên ban đêm mốc mặc định có thể lùi về mốc sớm hơn.
- Lần cào đầu sau nhiều ngày tắt máy, với Chính phủ, Nhân Dân, Tuổi Trẻ: crawler đọc lùi tới 100 trang mỗi chuyên mục, gom
  cả bài từ nhiều năm trước, tải hết rồi mới loại bài quá 7 ngày. Bài của báo nào chỉ vào Postgres khi báo đó
  xong. Số đo ở mục "Chạy thật". Lượt worker đầu sau đó cũng nặng: embedding bài của 7 ngày, gom lại cửa sổ dài, đặt tên
  nhiều sự kiện trên CPU.
- `outputs/news_event_streaming/thang12/replay_thang12.sqlite` (1,5 GB) là đầu vào của bước chấm phần B: đừng xoá. Thư mục
  `outputs/` không vào git.
- `uv run` thiếu `--group embed` sẽ gỡ PyTorch khỏi `.venv`.
