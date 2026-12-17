# Bàn giao — ảnh bài báo (crawler → Postgres → API → web)

> Viết 01/12/2026, nhánh `feat/article-images`. Đọc kèm [`ingest.md`](ingest.md), `docs/tong-hop.md` mục 5.3.

## 1. Trạng thái

| Phần | Trạng thái |
|---|---|
| Tách ảnh từ HTML (`src/eventrank/ingest/images.py`, `EXTRACTOR_VERSION = "images-1"`), quy tắc riêng 8 báo | **Xong**, test trên Bronze thật thu gọn (`tests/fixtures/images/`) |
| Bảng `article_images`, `article_image_scans` (`infra/db/migrations/012_article_images.sql`) | **Xong**, đã áp vào DB local 01/12 |
| Ghi DB idempotent `image_sink.replace_article_images` | **Xong**, có test |
| Cào tiếp diễn: `automation/pipeline.py` thêm `images` vào silver/clean_silver; `automation/db_sink.py` ghi `article_images` (method `crawler`) | **Xong**, có test |
| `ingest images from-bronze` | **Đã chạy thật** trên DB local: 8.583 bài, 8.478 có ảnh, 22.826 ảnh |
| `ingest images fetch-pages` | Có test (MockTransport); chạy thật chỉ lát thử `--limit 3`/báo (18 trang) |
| **Backfill ~26 nghìn bài lịch sử** (nhập từ Silver R2, không có HTML) | **CHƯA chạy — chờ người dùng quyết** (xem mục 4) |
| API: `image` của sự kiện, `thumbnail_url`, `images` của bài | **Xong**, có test |
| Web: thẻ sự kiện (trang chủ, danh sách), ảnh đầu trang sự kiện, ảnh nhỏ trong danh sách bài, thư viện ảnh trang bài | **Xong**, `npm run build` xanh |

## 2. Quyết định: hotlink + `no-referrer`, không lưu bytes ảnh

- Chỉ lưu **URL CDN của báo + chú thích + alt**. Web hiển thị thẳng từ CDN báo (hotlink). Không tải, không lưu bytes ảnh
  (không tốn dung lượng, không phải lo bản quyền lưu trữ lại; ảnh luôn kèm dòng "Ảnh: <tên báo>" và link bài gốc).
- Mọi thẻ `<img>` đi qua `apps/web/src/components/ArticleImage.tsx` với **`referrerPolicy="no-referrer"`**: CDN Dân Trí
  trả **403** khi Referer là domain lạ, **200** khi không có Referer. Thêm `<img>` mới ở chỗ khác → dùng component này.
- Ảnh lỗi (CDN đổi URL, chặn) → component ẩn ảnh, giữ nền trung tính (khung tỉ lệ cố định, không nhảy bố cục).
- URL giữ nguyên query: VnExpress ký URL bằng tham số `s=`, VietNamNet `s=`; sửa query là ảnh 403.

## 3. Bảng và cách chọn ảnh

| Bảng | Khoá | Nội dung |
|---|---|---|
| `article_images` | `(article_id, position)`, FK `articles` ON DELETE CASCADE | `url` (CHECK `https://`), `caption`, `alt`; `position` 0 = ảnh đầu trong bài |
| `article_image_scans` | `article_id` | `method` `bronze`/`page`/`crawler`, `extractor_version`, `n_images`, `status` `ok`/`failed`/`no_html`, `error`, `scanned_at`. Có dòng = đã quét (kể cả 0 ảnh) → `fetch-pages` không tải lại |

- `replace_article_images(conn, article_id, images, method, status="ok", error=None)`: một transaction xoá ảnh cũ, chèn
  mới (đánh lại `position`, bỏ URL không https, bỏ trùng, ≤ 30), upsert dòng quét. `status != ok` **không xoá** ảnh đã có.
  **Không đụng** `articles.content_hash/updated_at` (worker không xử lý lại bài chỉ vì ảnh).
- **Ảnh đại diện sự kiện** (`src/eventrank/serving/article_images.py`, `EVENT_IMAGE_SQL`): trong các bài thành viên CÓ ảnh,
  sắp `event_articles.similarity DESC NULLS LAST, is_medoid DESC, published_at ASC`, lấy ảnh `position` nhỏ nhất. Tính
  **một lần** lúc `DbEventStore` nạp (0,24 s trên DB local, 21.797 sự kiện) — không truy vấn mỗi request. Backend CSV
  (`EVENTS_BACKEND=files`) hoặc DB chưa áp 012 → `image = null`.
- `thumbnail_url` (danh sách bài, bài trong trang sự kiện) và `images` (trang bài): một truy vấn mỗi request qua pool
  Postgres chung của API; DB lỗi/thiếu → `null`/`[]`, trang không hỏng. **Ngắt mạch:** lỗi một lần → 45 s sau đó trả
  rỗng ngay, không chờ pool (`apps/api/main.py` `IMAGES_DB_BACKOFF_S`). Bật mặc định khi chạy thật
  (`create_app(article_images_db=…)`; test tắt).
- ⚠ API nạp ảnh sự kiện lúc khởi động/nạp lại (`EventReloader` chỉ nạp lại khi worker có bước mới). Chạy `images …`
  xong muốn thấy ảnh trên trang chủ ngay → **khởi động lại API**.

## 4. Lệnh

```bash
uv run --group embed python -m eventrank.ingest images status                       # đã quét / có ảnh theo báo
uv run --group embed python -m eventrank.ingest images from-bronze [--source S] [--limit N] [--rescan]
uv run --group embed python -m eventrank.ingest images fetch-pages --source S [--limit N] [--retry-failed]
```

- `from-bronze`: đọc `CRAWLER_DATA_DIR/bronze/<source>/<article_id>.json` (mặc định `data/`), chỉ bài có trong `articles`,
  bỏ bài đã quét. Không mạng. ~8,5 phút cho 8.583 bài (Tuổi Trẻ chậm nhất: Bronze là cả trang ~500 KB).
- `fetch-pages`: bài **chưa có dòng quét**, mới nhất trước → GET trang qua `PoliteClient` (UA trung thực
  `CRAWLER_USER_AGENT`, robots.txt, ≥ 2 s/domain, mỗi bước chuyển hướng tính một request) → khung nội dung như
  `automation/pipeline.py` → ảnh; không có ảnh nội dung → `og:image` / JSON-LD `image`. 404/410, lỗi mạng, 5xx hết
  lượt thử → `failed` (không tự tải lại; `--retry-failed` quét lại các bài `failed`). Một **403 lẻ không ghi dòng
  quét** (lần chạy sau thử lại); 403 hai lần liên tiếp hoặc robots cấm → **dừng, mã thoát 2, báo người dùng, KHÔNG
  vượt chặn**. Một bài ghi DB lỗi (URL lạ…) → bài đó `failed`, lệnh chạy tiếp.
- **Backfill còn chờ:** 26.270 bài chưa quét (≈ 4,7 nghìn baochinhphu → 5,4 nghìn tuoitre…; dantri/qdnd đã đủ). Ở 2 s/trang
  mỗi báo chạy song song được (khác domain) nhưng mỗi báo ~1,5–3 giờ. Chạy từng báo, theo dõi `images status`:
  `… images fetch-pages --source tuoitre` (không `--limit`). Chỉ chạy khi người dùng đồng ý.

## 5. Quy tắc tách ảnh (số đo trên Bronze thật)

Chi tiết trong docstring `images.py`. Tóm tắt: chỉ lấy ảnh trong **thân bài** (`_RULES[source].bodies`), bỏ hộp bài liên
quan (VCCorp `RelatedOneNews`/`kbwscwl-relatedbox`, QĐND `article-thumbnail`, Nhân Dân `article-relate`, VietNamNet
`ck-cms-insert-news`/`ck-cms-wiki-news`), bảng xếp hạng bóng đá, `noscript`; bỏ `.svg`, icon/logo/avatar,
`google_news_icon`, ảnh `width` < 100; khử trùng theo URL và tên file; ≤ 30 ảnh. URL: VCCorp (tuoitre, thanhnien,
baochinhphu) lấy `src` = bản `thumb_w/640–777` (bản gốc `data-original` 2000–2560 px quá nặng cho thẻ), Dân Trí
`data-src` (`thumb_w/1020`), báo khác `data-original`/`data-src`/`src`; bỏ `data:`; mã hoá dấu cách (QĐND).

Số ảnh trung bình/bài sau lọc — toàn bộ Bronze có trong DB (`from-bronze`, 01/12/2026):

| Báo | Bài | Có ảnh | Ảnh/bài |
|---|---|---|---|
| baochinhphu | 1.098 | 98% | 2,46 |
| dantri | 1.028 | 98% | 1,96 |
| nhandan | 1.553 | 96% | 3,14 |
| qdnd | 449 | 100% | 2,94 |
| thanhnien | 729 | 100% | 2,25 |
| tuoitre | 2.547 | 100% | 2,94 |
| vietnamnet | 745 | 100% | 2,39 |
| vnexpress | 434 | 100% | 2,28 |

Bài 0 ảnh đã xem tay (vd. Dân Trí "em trai đâm anh ruột…"): bài thật sự không có ảnh, chỉ có ảnh thu nhỏ bài liên quan.
Tỉ lệ có chú thích ở ảnh 85–98%; `alt` thấp ở QĐND (0%), Nhân Dân/VietNamNet (25–33%, alt là tên file nên bị bỏ) — web
dùng chú thích hoặc tiêu đề thay alt.

## 6. Cạm bẫy

- Bronze của tuoitre/thanhnien/vietnamnet/vnexpress là **cả trang** (`extract_raw_html` trả `str(soup)`): đừng gom mọi
  `<img>` (26–36/bài, lẫn logo, icon mạng xã hội, ảnh bài liên quan ở thanh bên).
- Nhân Dân: ảnh đầu bài nằm ở `figure.article__avatar`, NGOÀI `div.article__body` → `bodies` có hai selector.
- `src/eventrank/ingest/images.py` import `crawler.ingest_<source>` (thư mục gốc repo) một cách lười: chạy CLI từ gốc repo;
  không import được thì dùng cả trang (kết quả như nhau vì đã thu hẹp về thân bài).
- Đổi quy tắc tách ảnh → tăng `EXTRACTOR_VERSION`, chạy lại `from-bronze --rescan` (không mạng); bài `page` muốn quét lại
  phải xoá dòng quét của chúng (cân nhắc số request).
