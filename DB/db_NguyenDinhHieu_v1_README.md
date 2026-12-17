# Database EventRank (Postgres), bản 04/11/2026

Bản sao database `eventrank` của Nguyễn Đình Hiếu: bài báo (Silver), sự kiện sau gom cụm, tên sự kiện, điểm xu hướng
theo giờ và vector bài. Tải về rồi khôi phục là có ngay một DB giống hệt, không phải chạy lại pipeline.

> Cập nhật README 04/11/2026 (chiều): thêm bước tạo bảng tài khoản (003–006), cách cho web đọc DB, phần xử lý lỗi.
> Dữ liệu (file dump) **không đổi**. README trước đó được giữ ở `README_cu_2026-11-04.md`.

## Các file trong thư mục này

| File | Nội dung |
|---|---|
| `eventrank_2026-11-04.dump` | Bản dump định dạng custom của `pg_dump` 18.6 (`-Fc`, nén), 146.600.891 byte |
| `SHA256SUMS` | Mã kiểm tra của file dump |
| `schema/001_ingest.sql`, `schema/002_events.sql` | Hai migration tạo nên các bảng **có trong dump** |
| `schema/003_auth.sql` … `schema/006_admin.sql` | Các bảng tài khoản, tính năng người dùng, thông báo, quản trị. **Không có trong dump**, tạo bằng `make db-migrate` (bước 5). Chép ở đây chỉ để đọc cấu trúc |
| `README_cu_2026-11-04.md` | Bản README trước khi cập nhật |

## Trong DB có gì

| Bảng | Số dòng | Nội dung |
|---|---:|---|
| `sources` | 6 | Các báo: tuoitre, thanhnien, vietnamnet, nhandan, vnexpress, baochinhphu |
| `articles` | 28.725 | Bài báo theo hợp đồng Silver (`article_id = sha256(url)`), đăng từ 2008 đến 19/09/2026, 76% trong 01/08–19/09/2026 |
| `crawl_runs` | 12 | Các lần nạp Silver vào DB |
| `events` | 19.938 | Sự kiện (4.213 sự kiện có từ 2 bài). Tên hiển thị ở cột `display_name` |
| `event_articles` | 28.725 | Bài nào thuộc sự kiện nào (mỗi bài đúng một sự kiện), có cờ `is_medoid` và `similarity` |
| `event_names` | 19.938 | Tên hiện hành của từng sự kiện: nguồn tên (model, medoid, title), phiên bản mô hình đặt tên |
| `event_assignment_log` | 28.725 | Lịch sử gán bài vào sự kiện |
| `trend_scores` | 18.396 | Điểm xu hướng của mọi sự kiện ứng viên mỗi giờ, 01/08–20/09/2026 (1.200 mốc) |
| `trend_baselines` | 24 | Mức nền số bài theo giờ trong ngày |
| `article_embeddings` | 28.725 | Vector 768 chiều của mô hình `bkai_ft_v1_s44`, `bytea` float32 little-endian, đã chuẩn hoá L2 |
| `category_map` | 61 | Chuyên mục gốc của từng báo → tên chuyên mục chung |
| `worker_runs` | 2 | Các lần nạp kết quả pipeline (run `2026-11-03_v2`) |
| `most_read_snapshots` | 0 | Ảnh chụp hộp "Xem nhiều", chưa có dữ liệu |
| `app_clock`, `schema_migrations` | 1, 2 | Đồng hồ hệ thống; danh sách migration đã áp (001, 002) |

**Không có trong dump:** các bảng tài khoản và người dùng (`users`, `user_sessions`, `event_bookmarks`, `notifications`,
`audit_logs`… của migration 003–006). Đó là dữ liệu cá nhân trên từng máy, không chia sẻ. Bước 5 tạo các bảng này,
**rỗng**; tài khoản admin đầu tiên tạo ở bước 5.

Phiên bản mô hình: embedding `bkai_ft_v1_s44`, gom cụm `v1` (agglomerative, ngưỡng 0,83, cửa sổ 48 giờ), đặt tên
`vit5_v1_s42`, xu hướng `t2`. Mô tả cột chi tiết nằm trong chú thích của `schema/*.sql`.

## Lưu ý trước khi dùng

- **Tên sự kiện ngày 14–15/09/2026 đang bị ẩn.** Sự kiện thuộc cửa sổ của tập test đặt tên, cùng sự kiện có tên gần
  trùng (1.027 sự kiện, `events.name_hidden = true`), chỉ lưu tiêu đề bài đại diện. Tên do mô hình sinh không có trong
  DB, nên người viết tên mù cho tập test vẫn mở được DB này.
- Điểm xu hướng **chưa được đánh giá** (chưa có nhãn "Xem nhiều"). Tên do mô hình sinh, chưa có người duyệt.
- Gom cụm chạy trên toàn kho, nên khi xem lại một giờ trong quá khứ, cụm và tên vẫn được tính từ cả bài đăng sau giờ đó.
- Dump không chứa role, quyền, mật khẩu hay extension PostGIS.

## Cài đặt (làm tại gốc repo `Ranking-Event-Detection`)

Tóm tắt: cài Postgres ≥ 18 → tạo role + DB → tải dump → kiểm SHA256 → `pg_restore` → `make db-migrate` → kiểm tra.
Khoảng 10 phút, phần lớn là tải 147 MB.

### 1. Cài Postgres ≥ 18

File dump do `pg_dump` 18 tạo nên **`pg_restore` phải là bản 18 trở lên**. Server có thể là bản 16 trở lên.

```bash
sudo apt install postgresql postgresql-client
pg_restore --version        # phải ≥ 18
```

Kho apt chỉ có bản cũ hơn 18: thêm kho PGDG theo https://www.postgresql.org/download/linux/ubuntu/, hoặc dùng Docker (3b).

### 2. Tạo role và database (một lần)

Mật khẩu **tự đặt**, chỉ dùng trên máy mình. Không dùng ký tự `' @ : / ? # %` (làm hỏng lệnh SQL hoặc URL kết nối).

```bash
read -rs -p "Mật khẩu DB: " PW; echo
sudo -u postgres psql -c "CREATE ROLE eventrank LOGIN CREATEDB PASSWORD '$PW';"
sudo -u postgres createdb -O eventrank eventrank
```

Rồi thêm vào `.env` ở gốc repo (cùng một mật khẩu):

```bash
echo "DATABASE_URL=postgresql://eventrank:$PW@127.0.0.1:5432/eventrank" >> .env
```

Đã có DB `eventrank` chứa dữ liệu riêng: khôi phục vào tên khác (ví dụ `createdb -O eventrank eventrank_hieu`) để không đè.

### 3. Tải file từ R2

Bucket `vietnam-news-datalake`, prefix `db_NguyenDinhHieu/v1/`. Khoá R2 loại **chỉ đọc** là đủ, đặt trong `.env`
(`R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`). Không dán khoá vào lệnh hay tin nhắn.

```bash
uv run --group embed python - <<'PY'
import os, boto3
from dotenv import load_dotenv
load_dotenv(".env")                      # .env ở gốc repo (thư mục đang đứng)
s3 = boto3.client("s3", endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
                  aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"],
                  aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"], region_name="auto")
os.makedirs("data/db_dump/schema", exist_ok=True)
for o in s3.list_objects_v2(Bucket="vietnam-news-datalake", Prefix="db_NguyenDinhHieu/v1/")["Contents"]:
    dst = "data/db_dump/" + o["Key"].removeprefix("db_NguyenDinhHieu/v1/")
    s3.download_file("vietnam-news-datalake", o["Key"], dst)
    print(dst, o["Size"])
PY
cd data/db_dump && sha256sum -c SHA256SUMS && cd -     # phải in: eventrank_2026-11-04.dump: OK
```

`uv run` luôn kèm `--group embed` (thiếu thì uv gỡ PyTorch khỏi `.venv`). `data/` không vào git.

### 3a. Khôi phục bằng Postgres cài trên máy

```bash
pg_restore -h 127.0.0.1 -U eventrank -d eventrank --no-owner --no-acl data/db_dump/eventrank_2026-11-04.dump
```

Hỏi mật khẩu ở bước 2. Khoảng 30 giây, không in lỗi nào.

### 3b. Khôi phục bằng Docker

Dùng `make db-up` của repo (server `postgres:16`, cổng **5433**, cần `POSTGRES_PASSWORD` trong `.env`), rồi chạy
`pg_restore` bản 18 trong container:

```bash
docker run --rm -it --network host -v "$PWD/data/db_dump":/d postgres:18 \
  pg_restore -h 127.0.0.1 -p 5433 -U eventrank -d eventrank --no-owner --no-acl /d/eventrank_2026-11-04.dump
```

`DATABASE_URL` khi dùng Docker đổi cổng thành 5433.

### 4. Kiểm tra dữ liệu

```bash
psql "$(grep '^DATABASE_URL=' .env | cut -d= -f2-)" -c "SELECT count(*) FROM events"            # 19938
psql "$(grep '^DATABASE_URL=' .env | cut -d= -f2-)" -c "SELECT filename FROM schema_migrations"  # 001_ingest.sql, 002_events.sql
```

### 5. Tạo các bảng tài khoản (003–006)

Cần nhánh repo **có** các file `infra/db/migrations/003_auth.sql` … `006_admin.sql` (kiểm bằng
`ls infra/db/migrations/`). Có rồi thì:

```bash
make db-status      # 001, 002: applied; 003–006: chưa áp
make db-migrate     # tạo bảng 003–006 (rỗng), chạy lại không làm gì
```

Đăng ký trên web luôn tạo tài khoản `user`. Tạo admin đầu tiên bằng dòng lệnh (hỏi mật khẩu, không in ra):

```bash
uv run --group embed python -m eventrank.accounts create-user --email <email của bạn> --name "<tên>" --role admin
```

**Đừng** chạy `make db-migrate` trên nhánh chưa có `002_events.sql`: `db-status` sẽ báo `missing` cho 002. Dữ liệu
không hỏng, nhưng số migration lệch. Đổi sang nhánh có đủ file rồi mới chạy.

### 6. Cho web đọc từ DB

Thêm vào `.env`, rồi chạy web:

```bash
echo "EVENTS_BACKEND=db" >> .env
make dev                                   # API :8000 + web :5173
curl -s http://127.0.0.1:8000/api/runs/current | head -c 200     # có "n_su_kien":19938
```

Không đặt `EVENTS_BACKEND` thì API đọc thư mục run trong `data/runs/` (mặc định `files`).

### 7. Khôi phục lại từ đầu

Muốn làm sạch rồi khôi phục lại (mất **mọi** dữ liệu trong DB này, kể cả tài khoản đã tạo):

```bash
sudo -u postgres dropdb eventrank && sudo -u postgres createdb -O eventrank eventrank
# rồi làm lại bước 3a/3b và 5
```

## Lỗi thường gặp

| Hiện tượng | Nguyên nhân, cách sửa |
|---|---|
| `password authentication failed for user "eventrank"` | Mật khẩu trong `.env` khác mật khẩu đã đặt cho role, hoặc chưa tạo role. Đặt lại: `sudo -u postgres psql -c "ALTER ROLE eventrank PASSWORD '<mk>'"` rồi sửa **cả** các dòng URL trong `.env` cho khớp |
| `database "eventrank_test" does not exist` (khi chạy test) | Role có CREATEDB thì tạo: `createdb -h 127.0.0.1 -U eventrank eventrank_test`, hoặc bỏ trống `TEST_DATABASE_URL` |
| `pg_restore: error: unsupported version … in file header` | `pg_restore` cũ hơn 18. Cài bản 18 (bước 1) hoặc dùng Docker (3b) |
| `role "eventrank" already exists` | Đã tạo từ trước, bỏ qua; chỉ cần đúng mật khẩu |
| `relation "…" already exists` khi `pg_restore` | DB không trống. Khôi phục vào DB mới (bước 2, tên khác) hoặc làm bước 7 |
| `make db-status` báo `missing` cho 002 | Nhánh repo chưa có `002_events.sql`. Đổi nhánh, không chạy `db-migrate` |
| Web không thấy sự kiện / báo 503 | Thiếu `EVENTS_BACKEND=db` hoặc `DATABASE_URL` sai; xem log của API |
| `sha256sum` báo `FAILED` | File tải về hỏng hoặc chưa tải xong. Tải lại bước 3 |

## Xem dữ liệu

- **VS Code:** extension "PostgreSQL" (Chris Kolkman) → kết nối host `127.0.0.1`, user `eventrank`, mật khẩu của bạn,
  port `5432`, **Standard Connection** (không SSL), database `eventrank`. Nhấp phải bảng → **Select Top 1000**; nhấp phải
  database → **New Query**, chạy bằng **F5**.
- **DBeaver / pgAdmin:** cùng thông số trên.

Truy vấn mẫu:

```sql
-- 20 sự kiện "nổi bật" nhất (tổng điểm xu hướng theo giờ)
SELECT event_id, display_name, size, n_sources, first_seen, round(total_score::numeric, 1) AS tong_diem
FROM events ORDER BY total_score DESC NULLS LAST LIMIT 20;

-- bảng xu hướng tại một giờ
SELECT ts.rank, e.display_name, round(ts.score::numeric, 3) AS diem, ts.n_articles, ts.n_sources
FROM trend_scores ts JOIN events e USING (event_id)
WHERE ts.trend_version = 't2' AND ts.t = '2026-09-10 20:00+07'
ORDER BY ts.rank LIMIT 10;

-- các bài của một sự kiện
SELECT a.source, a.published_at, a.title, ea.is_medoid, round(ea.similarity::numeric, 3) AS cosine
FROM event_articles ea JOIN articles a USING (article_id)
WHERE ea.event_id = 'E20260910-e084ae62' ORDER BY a.published_at;

-- số sự kiện theo chuyên mục
SELECT category_std, count(*) FROM events WHERE size >= 2 GROUP BY 1 ORDER BY 2 DESC;
```

Đọc vector trong Python:

```python
import numpy as np, psycopg
with psycopg.connect("postgresql://eventrank:<mật khẩu>@127.0.0.1:5432/eventrank") as c:
    aid, blob = c.execute("SELECT article_id, vec FROM article_embeddings LIMIT 1").fetchone()
    v = np.frombuffer(blob, dtype="<f4")      # shape (768,), ‖v‖ = 1
```

## Nguồn gốc

- Bài báo: Silver trên R2 (`silver/*/*.jsonl`), nạp bằng `python -m eventrank.ingest import-jsonl`.
- Sự kiện, tên, điểm: lần chạy pipeline `2026-11-03_v2` (bản trên R2: `events_NguyenDinhHieu/v2/`), nạp bằng
  `python -m eventrank.serving.db_import` (`make db-import-run`). Trước khi ghi, bước nạp tính lại điểm xu hướng và đối
  chiếu top-20 từng giờ với `xu_huong.csv`.
- Dump: `pg_dump -Fc --no-owner --no-acl --exclude-extension=postgis` ngày 04/11/2026. Đã thử khôi phục vào DB trống:
  cả 15 bảng có số dòng đúng như bản gốc.
- Tài liệu đầy đủ của dự án: `docs/tong-hop.md` trong repo (mục 16 database, 16.5 dump/khôi phục).
