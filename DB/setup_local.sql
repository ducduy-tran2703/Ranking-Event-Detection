-- Tạo role + database cho EventRank trên Postgres cài sẵn (Windows hoặc Linux), chạy MỘT lần bằng tài khoản superuser.
-- Script tự hỏi mật khẩu cho role `eventrank`, không nhận mật khẩu qua tham số dòng lệnh (tránh lộ trong lịch sử shell).
--
--   Windows:  & "C:\Program Files\PostgreSQL\16\bin\psql.exe" -U postgres -h 127.0.0.1 -f DB/setup_local.sql
--   Linux:    sudo -u postgres psql -f DB/setup_local.sql
--
-- Chạy lại an toàn: role/DB đã có thì giữ nguyên, chỉ đặt lại mật khẩu. Script KHÔNG xoá gì.
-- Sau đó: ghi DATABASE_URL / REPLAY_DATABASE_URL / TEST_DATABASE_URL vào .env (xem DB/README.md) rồi `make db-migrate`.
\set ON_ERROR_STOP on
\prompt 'Mat khau moi cho role eventrank: ' app_pw

-- CREATEDB: test `make test-db` tự tạo DB tạm rồi xoá; không cấp SUPERUSER.
SELECT 'CREATE ROLE eventrank LOGIN CREATEDB'
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'eventrank') \gexec
ALTER ROLE eventrank WITH LOGIN CREATEDB PASSWORD :'app_pw';

-- eventrank: DB chính (crawler nạp bài, worker gom cụm, web đọc).
SELECT 'CREATE DATABASE eventrank OWNER eventrank ENCODING ''UTF8'' TEMPLATE template0'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'eventrank') \gexec
-- eventrank_replay: phát lại Silver theo đồng hồ giả (đo nhịp gom cụm, không đụng DB chính).
SELECT 'CREATE DATABASE eventrank_replay OWNER eventrank ENCODING ''UTF8'' TEMPLATE template0'
WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'eventrank_replay') \gexec

SELECT rolname, rolcanlogin, rolcreatedb FROM pg_roles WHERE rolname = 'eventrank';
SELECT datname, pg_catalog.pg_get_userbyid(datdba) AS owner FROM pg_database WHERE datname LIKE 'eventrank%';
