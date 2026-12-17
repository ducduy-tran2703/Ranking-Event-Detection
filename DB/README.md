# Cài database cho pipeline gom cụm (DB rỗng, nạp lại từ đầu)

Dùng cho máy **đã cài sẵn Postgres ≥ 16** (máy chạy thật của nhóm). Không cần Docker, không cần bản dump.
Bảng và cột do migration `infra/db/migrations/` tạo — đó là nguồn duy nhất, thư mục này không chép lại SQL schema.

> Bản dump cũ `db_NguyenDinhHieu_v1_eventrank_2026-11-04.dump` (sự kiện 08–09/2026, gom bằng agglo) và hướng dẫn
> khôi phục ở `db_NguyenDinhHieu_v1_README.md` vẫn giữ để tham khảo, nhưng **không dùng** cho pipeline này (phương án b:
> DB rỗng → nạp bài → gom cụm từ đầu). File dump không commit (`.gitignore`).

## 1. Tạo role và database (một lần, cần mật khẩu superuser `postgres`)

```powershell
# Windows (đường dẫn psql đổi theo phiên bản đã cài)
& "C:\Program Files\PostgreSQL\16\bin\psql.exe" -U postgres -h 127.0.0.1 -f DB/setup_local.sql
```

```bash
# Linux
sudo -u postgres psql -f DB/setup_local.sql
```

Script hỏi mật khẩu cho role `eventrank`, tạo `eventrank` (DB chính) và `eventrank_replay` (phát lại để đo, không đụng DB chính).
Chạy lại không xoá gì.

## 2. Ghi `.env` (không commit, không gửi cho ai)

Chép `.env.example` thành `.env`, sửa các dòng sau (thay `<mat-khau>` bằng mật khẩu vừa đặt; ký tự đặc biệt trong mật khẩu
phải mã hoá URL, ví dụ `@` → `%40`):

```
DATABASE_URL=postgresql://eventrank:<mat-khau>@127.0.0.1:5432/eventrank
REPLAY_DATABASE_URL=postgresql://eventrank:<mat-khau>@127.0.0.1:5432/eventrank_replay
TEST_DATABASE_URL=postgresql://eventrank:<mat-khau>@127.0.0.1:5432/eventrank_replay
EVENTS_BACKEND=db
CRAWLER_USER_AGENT=EventRankBot/0.1 (+<email hoặc trang liên hệ thật của nhóm>)
```

`CRAWLER_USER_AGENT` phải trung thực (tên bot + liên hệ thật, không bắt đầu bằng `Mozilla/`) — quy tắc thu thập của dự án.

## 3. Áp migration và kiểm tra

```bash
make db-migrate      # áp 001 → 011 (chạy lại không làm gì)
make db-status       # mọi migration ở trạng thái applied
make test-db         # test cần Postgres
```

## 4. Nạp dữ liệu

| Bước | Lệnh | Ghi chú |
|---|---|---|
| Danh sách 8 báo | `uv run --group embed python -m eventrank.ingest sources` | từ `configs/sources.yaml` |
| Bài lịch sử 08–09/2026 (4 báo đã làm sạch, 14.742 bài) | `make ingest-import SILVER_GLOB='data/legacy/clean_silver/silver_demo.jsonl'` | idempotent theo `article_id`; cần cho mức nền giờ của điểm xu hướng |
| Bài mới liên tục | `make crawler` | 30 phút/lần, ≥ 2 giây/request; danh sách báo trong `data/state/schedule.json` |
| Gom cụm + đặt tên + xu hướng + nâng hạng | `make worker` | `docs/handoff/clust-pipeline.md`, `docs/handoff/worker.md` |

`silver_demo.jsonl` là bản ghép 4 file `silver_<báo>.jsonl` cùng thư mục, nên chỉ nạp nó (nạp trùng cũng không sinh bài đôi).
Giá trị `source` viết hoa trong file (`BAOCHINHPHU`…) được hợp đồng ingest chuyển về chữ thường.

## Chuyển sang máy khác

Chỉ cần lặp lại mục 1–4 trên máy đó: không có đường dẫn tuyệt đối, không phụ thuộc tên máy. Postgres khác cổng thì sửa cổng
trong ba URL. Muốn mang theo dữ liệu đã có: `pg_dump -Fc -d eventrank -f eventrank.dump` rồi `pg_restore -d eventrank eventrank.dump`
trên máy mới (bản `pg_restore` phải ≥ bản `pg_dump`).
