# Hướng dẫn cài và chạy toàn bộ dự án

Dành cho người clone dự án về và muốn chạy đủ: cào 8 báo → Postgres → gom sự kiện → đặt tên → bảng xu hướng → web, kèm hỏi đáp RAG nếu cần.
Dùng được cho Windows (PowerShell) và Linux/WSL. Cập nhật 25/12/2026.

- Cài lần đầu: làm lần lượt mục 1 → 7.
- Đã chạy bản `dev` trước 25/12: xem [mục 8](#8-nâng-cấp-từ-bản-cũ).
- Gặp lỗi: xem [mục 12](#12-sự-cố-thường-gặp).

## 1. Chọn mức cần chạy

| Mức | Có gì | Cần cài và tải |
|---|---|---|
| **A. Pipeline và web** (nên bắt đầu ở đây) | Cào báo, gom sự kiện, đặt tên, xu hướng, web | Mục 2 → 7: công cụ, Postgres, 2 mô hình (~2 GB) |
| **B. Thêm hỏi đáp RAG** | Mức A + chatbot | Thêm Docker, gói dữ liệu 22/12 (~1,3 GB), mô hình NER, 4 biến Modal: [mục 9](#9-hỏi-đáp-rag-tuỳ-chọn) |
| **C. Chỉ sửa giao diện** | Web với dữ liệu mẫu, không cần Postgres | Mục 2, 3, rồi [mục 10](#10-chỉ-làm-giao-diện) |

Máy nên có 16 GB RAM (8 GB vẫn chạy được, xem [mục 11](#máy-ít-ram--8-gb)) và trống khoảng 6 GB ổ đĩa cho mức A. Không cần GPU.

```
 Báo (8 trang) ──► Crawler :8002 ──► Postgres :5432 ──► Worker ──► Postgres ──► API :8000 ──► Web :5173
                   (30 phút/lần)     bảng articles      (5 phút/vòng)  events,       │
                                                         embedding →    trend_scores  └─► Hỏi đáp RAG ──► Qdrant :6333
                                                         gom sự kiện →                                 └─► Modal (GPU)
                                                         đặt tên → xu hướng
```

## 2. Cài công cụ

| Công cụ | Phiên bản | Windows | Ubuntu / WSL |
|---|---|---|---|
| Git | bất kỳ | https://git-scm.com/download/win | `sudo apt install git make curl` |
| uv (tự cài Python 3.12) | mới nhất | `irm https://astral.sh/uv/install.ps1 \| iex` | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| **Node.js** | **≥ 20.19 hoặc ≥ 22.12** | `winget install --id OpenJS.NodeJS.LTS -e` | https://nodejs.org (bản LTS) |
| **PostgreSQL** | ≥ 16 | https://www.postgresql.org/download/windows/ | `sudo apt install postgresql` |
| Docker Desktop | tuỳ chọn | chỉ cần cho Qdrant (mức B), hoặc khi không muốn cài Postgres | như bên |

- **Node cũ hơn 20.19 không chạy được web** (Vite báo thiếu `styleText` hoặc thiếu `@rolldown/binding-…`). Nâng Node xong phải chạy lại `npm ci`.
- Windows: thêm `C:\Program Files\PostgreSQL\<phiên bản>\bin` vào `PATH` để dùng được `psql`. Cài xong thì mở PowerShell mới.
- Windows không cần `make`. Lệnh tương ứng nằm ở [bảng lệnh](#bảng-lệnh).
- Dùng WSL thì clone **bên trong** WSL, không dùng chung thư mục với bản clone trên Windows (khác kiểu xuống dòng và khác `.venv`).

## 3. Lấy mã và cài thư viện

```bash
git clone -b dev https://github.com/ducduy-tran2703/Ranking-Event-Detection.git
cd Ranking-Event-Detection
uv sync --group embed          # Python: tạo .venv, gồm PyTorch bản CPU
cd apps/web
npm ci                         # JavaScript
cd ../..
```

**Luôn kèm `--group embed`.** `uv sync` trần và `make install` sẽ gỡ PyTorch khỏi `.venv`, worker không chạy được.

Thư viện tách từ `pyvi` không nằm trong `.venv`: lệnh chạy worker tự lấy nó qua `--with pyvi`. Gọi worker theo cách khác mà thiếu phần này sẽ
báo `No module named 'pyvi'`.

Từ dừng tiếng Việt đã nằm trong Git (`src/eventrank/clustering/resources/`), không phải tải.

## 4. Tạo file `.env`

```bash
cp .env.example .env           # PowerShell: Copy-Item .env.example .env
```

| Biến | Mức A | Giá trị |
|---|---|---|
| `DATABASE_URL` | bắt buộc | `postgresql://eventrank:<mật khẩu>@127.0.0.1:5432/eventrank` (Postgres Docker: cổng `5433`) |
| `EVENTS_BACKEND` | bắt buộc | **đổi `files` thành `db`**. Quên bước này thì web không thấy sự kiện mới |
| `CRAWLER_USER_AGENT` | bắt buộc | Tên bot + email liên hệ thật của bạn. Không được bắt đầu bằng `Mozilla/`. Thiếu thì crawler không bật |
| `R2_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY` | cần để tải mô hình | Xin trưởng nhóm khoá **Object Read only** |
| `LAKE_BACKEND`, `LAKE_LOCAL_ROOT` | xem dưới | API đọc kho Silver lúc khởi động |
| `TEST_DATABASE_URL` | chỉ khi chạy test | URL Postgres của role có quyền `CREATEDB` |
| `POSTGRES_PASSWORD` | chỉ khi dùng Postgres Docker | tự đặt |
| `MODAL_PROXY_TOKEN_ID`, `MODAL_PROXY_TOKEN_SECRET`, `RAG_EMBEDDING_URL`, `RAG_LLM_URL` | mức B | lấy từ `.env.client` của người phụ trách RAG |

**API không khởi động nếu không đọc được kho Silver** (lỗi `No files found … silver/*/*.jsonl`). Chọn một trong hai:

- Có khoá R2: giữ `LAKE_BACKEND=r2`. Lần khởi động nào cũng tải khoảng 150 MB từ R2.
- Không có khoá, hoặc muốn API bật nhanh: đặt `LAKE_BACKEND=local` và `LAKE_LOCAL_ROOT=tests/fixtures`. Bảng xu hướng và trang sự kiện vẫn đủ vì đọc từ
  Postgres; chỉ các trang "Kho dữ liệu" hiện vài bài mẫu.

Không commit `.env`, không gửi khoá qua tin nhắn nhóm.

Biến tuỳ chọn của crawler: `CRAWLER_BLOCK_RETRY_SECONDS` (mặc định 600: báo chặn thì chờ 10 phút rồi thử lại một lần), `CRAWLER_CATCH_UP_DAYS` (mặc
định 3: nghỉ lâu thì cào bù mấy ngày), `CRAWLER_MAX_ARTICLE_AGE_DAYS` (mặc định 7).

## 5. Tải mô hình

`data/` không nằm trong Git nên mỗi máy phải tự tải.

| Mô hình | Dung lượng | Lấy từ | Đặt vào | Thiếu thì sao |
|---|---|---|---|---|
| **Embedding E5** | 1,1 GB | R2 `models/embedding/e5_v2_s43_NguyenDinhHieu/model/` | `data/models/e5-v4-cosent-s43_2026-10-30/` | Worker báo `thiếu mô hình embedding`, **không gom được sự kiện** |
| **Đặt tên ViT5** | 867 MB | R2 `models/naming/vit5_v1_s42_NguyenDinhHieu/model/` | `data/models/vit5-naming-s42_2026-11-03/` | Vẫn chạy, nhưng tên sự kiện là tiêu đề bài báo |
| NER BamiBERT (mức B) | 410 MB | R2 `models/ner/bamibert_qft_s44/best/` | `data/models/bamibert-qft-s44/best/` | Hỏi đáp vẫn chạy, bài mới không vào được RAG |
| `sbert-mast` (không bắt buộc) | 527 MB | Hugging Face `Tuibingu03/sbert-mast-dyncluster-event` (công khai) | `data/models/sbert-mast-dyncluster-event/` | Chỉ cần khi chưa có khoá R2, xem mục 5.2 |

### 5.1 Embedding và đặt tên (R2, cần khoá trong `.env`)

Lưu đoạn sau thành `data/temp/tai_r2.py` (tạo thư mục nếu chưa có). Chạy lại thì bỏ qua file đã tải đủ.

```python
import os
import sys
from pathlib import Path

import boto3
from dotenv import load_dotenv

load_dotenv(".env")
e = os.environ
s3 = boto3.client("s3", endpoint_url=f"https://{e['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com", region_name="auto",
                  aws_access_key_id=e["R2_ACCESS_KEY_ID"], aws_secret_access_key=e["R2_SECRET_ACCESS_KEY"])
bucket, prefix, target = e.get("R2_BUCKET", "vietnam-news-datalake"), sys.argv[1], Path(sys.argv[2])
for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
    for o in page.get("Contents", []):
        name = o["Key"][len(prefix):]
        if not name or name.endswith("/"):
            continue
        f = target / name
        f.parent.mkdir(parents=True, exist_ok=True)
        if f.exists() and f.stat().st_size == o["Size"]:
            print("da co", f)
            continue
        print(f"tai {f} ({o['Size'] / 1e6:.0f} MB)", flush=True)
        s3.download_file(bucket, o["Key"], str(f))
```

```bash
uv run --group embed python data/temp/tai_r2.py models/embedding/e5_v2_s43_NguyenDinhHieu/model/ data/models/e5-v4-cosent-s43_2026-10-30
uv run --group embed python data/temp/tai_r2.py models/naming/vit5_v1_s42_NguyenDinhHieu/model/ data/models/vit5-naming-s42_2026-11-03
```

Kiểm tra trước khi đi tiếp: mỗi thư mục mô hình phải có `config.json` và `model.safetensors` nằm **ngay bên trong**, không lồng thêm một tầng. File
`model.safetensors` của E5 nặng 1.112.197.096 byte, của ViT5 là 903.834.408 byte. Thư mục E5 phải có cả thư mục con `1_Pooling`.

### 5.2 Chưa có khoá R2: chạy tạm bằng `sbert-mast`

Mô hình này công khai trên Hugging Face, không cần tài khoản. Chất lượng gom sự kiện thấp hơn E5 một chút, tên sự kiện là tiêu đề bài báo vì cũng chưa có ViT5.

```bash
uv run --group embed python -c "from huggingface_hub import snapshot_download as d; d('Tuibingu03/sbert-mast-dyncluster-event', revision='e204fe37ce29cd1c167b5d24208fe6410f158a7b', local_dir='data/models/sbert-mast-dyncluster-event')"
```

Lệnh trên đứt giữa chừng với `ConnectError` hay `WinError 10054` thì chạy lại; vẫn lỗi thì tải thẳng 6 file cần dùng. Trên PowerShell gõ `curl.exe`, không gõ
`curl`; tất cả trên một dòng:

```bash
curl -L --fail --retry 8 --retry-all-errors --create-dirs -o "data/models/sbert-mast-dyncluster-event/#1" "https://huggingface.co/Tuibingu03/sbert-mast-dyncluster-event/resolve/e204fe37ce29cd1c167b5d24208fe6410f158a7b/{config.json,vocab.txt,bpe.codes,added_tokens.json,tokenizer_config.json,model.safetensors}"
```

Sau đó sửa hai dòng trong `configs/pipeline.yaml`, mục `worker`, và đừng commit hai dòng này:

```yaml
  clustering_config: configs/clustering_pstar_sp.yaml
  closed_after_hours: 72
```

## 6. Chuẩn bị Postgres

### 6.1 Tạo database

Thay `<mật khẩu>` cho khớp `DATABASE_URL`.

```powershell
# Windows
psql -U postgres -c "CREATE ROLE eventrank LOGIN CREATEDB PASSWORD '<mật khẩu>'"
psql -U postgres -c "CREATE DATABASE eventrank OWNER eventrank ENCODING 'UTF8' TEMPLATE template0"
```

```bash
# Ubuntu / WSL
sudo -u postgres psql -c "CREATE ROLE eventrank LOGIN CREATEDB PASSWORD '<mật khẩu>'"
sudo -u postgres createdb -O eventrank eventrank
```

Không muốn cài Postgres: đặt `POSTGRES_PASSWORD` trong `.env`, chạy `docker compose --env-file .env -f infra/docker-compose.yml up -d --wait`, và dùng cổng
`5433` trong `DATABASE_URL`.

### 6.2 Chọn dữ liệu ban đầu

- **DB trống (nhanh nhất, đủ cho mức A).** Không làm gì thêm, crawler sẽ nạp bài mới.
- **Dữ liệu cũ của nhóm** (37.725 bài, 23.112 sự kiện, dữ liệu RAG; bắt buộc cho mức B): tải gói `snapshots/eventrank_2026-12-22/` (~1,3 GB) rồi làm theo
  bước 5b–7 trong `README.md` của gói. Mô hình thì tải theo mục 5 ở trên.

  ```bash
  uv run --group embed python data/temp/tai_r2.py snapshots/eventrank_2026-12-22/ data/temp/r2_snapshot_2026-12-22
  ```

  Gói có sẵn một tài khoản admin (xem README của gói): đổi mật khẩu ngay sau khi nạp.

### 6.3 Tạo bảng và tài khoản admin

```bash
uv run --group embed python -m eventrank.common.db migrate
uv run --group embed python -m eventrank.accounts create-user --email <email của bạn> --role admin
```

Lệnh đầu phải kết thúc với 14 dòng `applied`, dòng cuối là `014_article_terms.sql`. **Thiếu 014 thì worker không chạy.** Làm bước này cả khi đã nạp gói dữ liệu.
Lệnh sau hỏi mật khẩu; tài khoản này dùng để vào các trang `/admin/*`.

## 7. Chạy

```powershell
# Windows
.\infra\chay-tat-ca.cmd up -NoQdrant     # mức A; bỏ -NoQdrant nếu dùng mức B. Ctrl+C để tắt
.\infra\chay-tat-ca.cmd status
.\infra\chay-tat-ca.cmd down
```

```bash
# Ubuntu / WSL
QDRANT=0 make up                         # mức A; `make up` nếu dùng mức B. Ctrl+C để tắt
make status
make down
```

Mở **http://localhost:5173**. Lần đầu diễn ra như sau:

1. **Crawler cào ngay khi bật.** DB trống thì chỉ lấy bài của 24 giờ gần nhất, mỗi báo cào xong mới nạp vào Postgres. Có thể mất vài chục phút: mỗi báo cách nhau ít
   nhất 2 giây/request (Dân Trí 4 giây). Lượt cào bù 3 ngày hôm 24/12 lấy 2.615 bài trong khoảng 40 phút.
2. **Worker chạy 5 phút một vòng**, thấy bài mới thì gom, đặt tên, tính điểm. Vòng đầu phải tính vectơ cho mọi bài vừa cào nên lâu: lần chạy thật ngày 24/12 với 2.615 bài mất khoảng 13 phút trên CPU 16 luồng. Các vòng sau ngắn hơn nhiều: 131 bài mới mất 35 giây, 29 bài mất 20 giây.
3. **Web báo 503 cho tới khi worker xong vòng đầu.** Sau đó API tự nạp dữ liệu mới trong tối đa 60 giây.

Kiểm tra pipeline đã thông:

| Kiểm | Lệnh hoặc địa chỉ | Kết quả đúng |
|---|---|---|
| Crawler | http://localhost:8002/crawl/jobs | Job đang chạy hoặc `completed` |
| Bài vào DB | `uv run --group embed python -m eventrank.ingest status` | Cột bài mới 24 giờ > 0 |
| Worker | bảng `worker_runs` trong Postgres | `embed`, `recluster`, `name`, `trend` đều `ok` |
| API | http://localhost:8000/api/trending | JSON có danh sách sự kiện |

### Bảng lệnh

Trên Windows, chạy `$env:PYTHONUTF8 = "1"` một lần trong cửa sổ PowerShell trước các lệnh ở cột phải.

| Việc | Linux / WSL | Windows (PowerShell) |
|---|---|---|
| Áp migration | `make db-migrate` | `uv run --group embed python -m eventrank.common.db migrate` |
| Chỉ chạy crawler | `make crawler` | `$env:CRAWLER_DB_SINK = "1"; uv run --env-file .env --group embed uvicorn api.main:app --host 127.0.0.1 --port 8002 --workers 1` |
| Cào ngay một lượt | `make crawl-now` | `Invoke-RestMethod -Method Post http://127.0.0.1:8002/crawl/jobs -ContentType application/json -Body '{}'` |
| Một vòng worker | `make worker ARGS="--once"` | `uv run --group embed --with pyvi python -m eventrank.serving.worker --once` |
| Worker liên tục | `make worker` | như trên, thay `--once` bằng `--loop` |
| Chỉ chạy API | `make api` | `uv run --group embed uvicorn apps.api.main:app --host 127.0.0.1 --port 8000` |
| Chỉ chạy web | `cd apps/web && npm run dev` | `cd apps\web; npm run dev` |
| Tình trạng các báo | `make ingest-status` | `uv run --group embed python -m eventrank.ingest status` |

`make dev` chỉ bật API và web, không có crawler và worker.

## 8. Nâng cấp từ bản cũ

Đang có DB chạy bằng một bản `dev` cũ hơn:

1. Tắt mọi dịch vụ, `git pull`, rồi `uv sync --group embed`. Nâng Node nếu thấp hơn 20.19, sau đó `npm ci` trong `apps/web`.
2. Tải mô hình E5 nếu máy chưa có (mục 5.1).
3. Áp migration (mục 6.3). Nếu quên, worker dừng với thông báo `migration chưa áp: 014_article_terms.sql`.
4. Bật lại như mục 7. Không phải xoá hay gom lại dữ liệu cũ.

Vòng worker đầu sẽ lâu hơn bình thường: tách từ bài của 14 ngày gần nhất, tính lại điểm xu hướng của 48 giờ, và tính vectơ E5 cho bài của 7 ngày gần
nhất nếu DB chưa có. Sau vòng đó, các bài của 7 ngày gần nhất được gom lại, nên một số sự kiện cũ có thể tách, gộp hoặc đổi tên. Nếu hệ thống đã
tắt hơn 3 ngày thì sự kiện cũ đóng hết, bài mới chỉ gom với nhau.

Launcher dừng ở bước Postgres với migration `missing` nghĩa là DB từng áp một file không có trên nhánh này (hay gặp khi đổi nhánh). Worker chạy riêng vẫn
bỏ qua được. Hỏi người quản lý DB trước khi xoá dòng đó trong bảng `schema_migrations`.

## 9. Hỏi đáp RAG (tuỳ chọn)

1. Nạp gói dữ liệu 22/12 (mục 6.2): Postgres, chỉ mục BM25 vào `data/rag/bm25/`, và snapshot Qdrant.
2. Bật Docker Desktop. Dữ liệu Qdrant nằm trong volume Docker, chỉ phải nạp một lần.
3. Tải mô hình NER và tokenizer:

   ```bash
   uv run --group embed python data/temp/tai_r2.py models/ner/bamibert_qft_s44/best/ data/models/bamibert-qft-s44/best
   uv run --group embed python -X utf8 -m eventrank.rag.token_budget prepare
   ```

4. Điền 4 biến `MODAL_PROXY_*`, `RAG_*` vào `.env`.
5. Chạy `up` không kèm `-NoQdrant`, đăng nhập, vào **Hỏi đáp**.

Mô hình trả lời chạy trên GPU của Modal, **tốn tiền theo giờ dùng**. API tự đồng bộ bài mới vào RAG sau mỗi lượt cào, việc này cũng có thể bật GPU: đặt `RAG_AUTO_SYNC=0`
trong `.env` nếu chưa cần. Chi tiết: [handoff/rag.md](handoff/rag.md).

## 10. Chỉ làm giao diện

Không cần Postgres, crawler, worker hay mô hình:

```bash
LAKE_BACKEND=local LAKE_LOCAL_ROOT=tests/fixtures make dev     # vài bài mẫu
```

```powershell
$env:LAKE_BACKEND = "local"; $env:LAKE_LOCAL_ROOT = "tests/fixtures"; $env:PYTHONUTF8 = "1"
uv run --group embed uvicorn apps.api.main:app --host 127.0.0.1 --port 8000      # cửa sổ 1
cd apps\web; npm run dev                                                          # cửa sổ 2
```

Muốn có bảng xu hướng thì vẫn cần Postgres đã có sự kiện, hoặc một lần chạy pipeline trong `data/runs/`. Không có Postgres mà cần thử màn hình đăng nhập: đặt
`VITE_AUTH_MOCK=1`.

## 11. Vận hành hằng ngày

Phần này viết theo lệnh `make`; trên Windows dùng `.\infra\chay-tat-ca.cmd` và [bảng lệnh](#bảng-lệnh).

### `up` làm gì

1. Kiểm Postgres kết nối được và mọi migration đã áp. Thiếu migration thì chỉ cảnh báo, **không tự áp**.
2. Bật Qdrant, trừ khi tắt.
3. Bật crawler. Crawler cào theo khung 30 phút (:00 và :30, giờ VN). Khung hiện tại chưa cào thì cào ngay khi bật.
4. Bật API, rồi web ở cổng 5173.
5. Bật worker **chỉ khi RAM còn trống ≥ 2.000 MB**. Một vòng worker cần tới ~2,2 GB.
6. In bảng tình trạng rồi canh các dịch vụ; dịch vụ nào chết thì in 15 dòng cuối log.

Ctrl+C tắt crawler, API, web, worker. Postgres và Qdrant vẫn chạy. Log: `data/logs/<dịch vụ>.log`. PID: `data/run/<dịch vụ>.pid`.

| Linux / WSL (đặt trước lệnh) | Windows (thêm sau `up`) | Ý nghĩa |
|---|---|---|
| `CRAWLER=0` | `-NoCrawler` | Không bật crawler |
| `WORKER=0` / `WORKER=1` | `-NoWorker` / `-ForceWorker` | Không bật worker / ép bật dù RAM thấp |
| `WORKER_MIN_FREE_MB=2000` | `-WorkerMinFreeMB 2000` | Ngưỡng RAM để tự bật worker |
| `QDRANT=0` | `-NoQdrant` | Không bật Qdrant (Hỏi đáp chỉ còn tìm theo từ khoá) |
| `DETACH=1` | `-Detach` | Chạy nền, trả lại terminal; tắt bằng `down` |
| `QDRANT_STOP=1 make down` | `down -StopQdrant` | Tắt cả Qdrant |

### Máy ít RAM (≤ 8 GB)

API, web và crawler chiếm khoảng 1,2–1,5 GB. Máy 7,6 GB đã từng treo khi bật đủ cả cùng VS Code và trình duyệt. Thứ tự an toàn:

```bash
QDRANT=0 WORKER=0 make up       # cào + xem web
make ingest-status              # đợi crawler nạp bài (chạy ở terminal khác)
make down                       # tắt API/web cho đủ RAM
make worker ARGS="--once"       # gom bài mới thành sự kiện
QDRANT=0 WORKER=0 make up       # mở lại web
```

### Cào báo

- Mỗi lượt ghi `data/jobs/<job>/clean_silver/<báo>.jsonl`. Báo nào cào xong mới nạp vào bảng `articles`; nạp xong có file `<báo>.db-imported`.
  Thư mục `data/jobs` lớn dần, một lượt 2.600 bài chiếm khoảng 700 MB.
- Chỉ lấy bài chưa từng cào, bỏ bài đăng quá 7 ngày.
- Báo chặn hoặc chuyển hướng: chờ 10 phút, cào lại báo đó một lần (`phase: waiting_retry`); vẫn chặn thì để lượt sau.
- Tắt máy dưới 3 ngày: lượt đầu cào bù những ngày đã tắt. Tắt hơn 3 ngày: chỉ cào bù 3 ngày gần nhất và nạp DB một lần khi đủ các báo.
- Đổi lịch hoặc chọn báo: **Quản trị → Cài đặt hệ thống** (http://localhost:5173/admin/cai-dat), hoặc http://localhost:8002/docs → `PATCH /crawl/schedule`.
  Lịch lưu ở `data/state/schedule.json`. Mặc định đủ 8 báo, 30 phút/lần.
- Chỉ cào vài báo: `POST /crawl/jobs` với `{"sources": ["vnexpress"]}`.
- Tắt giữa chừng thì job bị đánh dấu `interrupted`, không tự cào bù trong cùng khung 30 phút. Phần còn thiếu được lượt sau lấy lại.

### Worker

Mỗi vòng: `embed` (vector cho bài mới) → `recluster` (gom lại bài của 7 ngày gần nhất rồi khớp với sự kiện cũ, nên bài có thể đổi sự kiện) → `name` (ViT5 đặt tên sự kiện ≥ 2 bài, ưu tiên bài
mới; sự kiện 1 bài dùng tiêu đề) → `trend` (điểm nóng, mốc 30 phút). Mỗi bước ghi một dòng vào `worker_runs`.

- Sự kiện đóng sau 7 ngày không có bài mới, hoặc ngay khi bật lại nếu hệ thống đã tắt hơn 3 ngày. Bản tin giá vàng, bạc, USD, xăng dầu: mỗi loại mỗi ngày một sự kiện, đóng khi sang ngày sau.
- Tạm dừng hoặc đổi chu kỳ khi đang chạy: trang Cài đặt hệ thống, có hiệu lực trong 30 giây.
- Tham số nằm ở `configs/pipeline.yaml` và `configs/clustering_pstar_agglo.yaml`. Thuật toán và số đo: [handoff/worker.md](handoff/worker.md).

### Đồng bộ RAG

- **Tự chạy sau mỗi lượt cào**: NER → chia đoạn → Qwen (Modal) → Qdrant → BM25, tối đa 200 bài mỗi lượt. Mới bật API thì đợi lượt cào kế tiếp.
- Chỉnh ở trang Cài đặt hệ thống: *Cùng lúc với cào báo / Theo chu kỳ / Tắt*, số bài mỗi lần, nút **Đồng bộ ngay**.
- Chạy tay: `make rag-sync ARGS="--max-articles 200"` (thêm `--dry-run` để chỉ đếm). Có thể bật GPU Modal.
- Lượt lỗi tự thử lại sau 5 → 15 → 45 phút, tối đa 3 lần.
- Phát lại dữ liệu cũ (`make ingest-replay`) không kích hoạt chế độ "Cùng lúc với cào báo": khi demo phát lại thì chọn **Theo chu kỳ**.

### Web và API

- Trang chủ mặc định chọn **giờ mới nhất có tin của đủ nhiều báo**. Mới cào được 1–2 báo thì vẫn hiện giờ cũ; xem giờ mới bằng nút chuyển giờ.
- **Hỏi đáp** (`/hoi-dap`) cần đăng nhập. Người dùng thường có giới hạn câu/ngày (`RAG_DAILY_LIMIT`), admin thì không. Câu đầu tiên sau lúc GPU nghỉ chờ
  **7–15 phút** vì Modal phải khởi động GPU.

### Xem dữ liệu

| Trang | Xem gì |
|---|---|
| http://localhost:5173/du-lieu/may-chu | Đường ống crawler → Postgres → worker → web, tự cập nhật 30 giây (cần đăng nhập) |
| http://localhost:5173/admin/thu-thap | Tình trạng cào từng báo |
| http://localhost:5173/admin/cai-dat | Lịch cào, đồng bộ RAG, worker |
| http://localhost:5173/admin/kho | Kho bài: thời gian, chuyên mục, chất lượng |
| http://localhost:8000/docs | Thử trực tiếp mọi API |
| http://localhost:6333/dashboard | Qdrant: collection `rag_v1_qwen_text_v1` |

Xem thẳng Postgres bằng DBeaver, pgAdmin, extension *PostgreSQL* của VS Code, hoặc `psql`, với thông số trong `DATABASE_URL`.

| Bảng | Chứa gì |
|---|---|
| `articles` | Bài báo: `source`, `title`, `published_at`, `content_text`; `dup_group_id` = nhóm bài gần trùng |
| `events` | Sự kiện: `display_name`, `size`, `n_sources`, `first_seen`, `status` |
| `event_articles` | Bài nào thuộc sự kiện nào (`is_medoid` = bài đại diện) |
| `event_names` | Mọi tên từng đặt cho sự kiện |
| `trend_scores` | Điểm nóng mỗi 30 phút: `t`, `rank`, `score` |
| `worker_runs`, `crawl_runs` | Lịch sử worker và lịch sử cào |
| `system_settings` | Cài đặt đổi trên trang Cài đặt hệ thống |

```sql
-- Bài theo báo, bài mới nhất
select source, count(*) so_bai, max(published_at) moi_nhat from articles group by 1 order by 1;

-- Bảng xếp hạng ở giờ mới nhất
select t.rank, round(t.score::numeric, 3) diem, e.display_name, e.size
from trend_scores t join events e using (event_id)
where t.t = (select max(t) from trend_scores) order by t.rank limit 10;

-- Các bài trong một sự kiện
select a.source, a.published_at, a.title, ea.is_medoid
from event_articles ea join articles a using (article_id)
where ea.event_id = '<event_id>' order by a.published_at;

-- Worker đã chạy gì, có lỗi không
select step, status, started_at, stats->>'seconds' giay, error from worker_runs order by started_at desc limit 10;

-- Bài mới chưa được gom (worker chưa chạy tới)
select count(*) from articles a left join event_articles ea using (article_id)
where a.published_at > now() - interval '7 days' and ea.article_id is null;
```

## 12. Sự cố thường gặp

| Hiện tượng | Nguyên nhân · cách xử lý |
|---|---|
| Worker: `thiếu mô hình embedding` | Chưa tải mô hình, hoặc giải nén lồng thêm một tầng thư mục: mục 5.1 |
| Worker: `migration chưa áp: 014_article_terms.sql` | Áp migration: mục 6.3 |
| Worker: `No module named 'pyvi'` | Gọi thiếu `--with pyvi`: dùng đúng lệnh trong [bảng lệnh](#bảng-lệnh) |
| `No module named 'torch'` hoặc `sentence_transformers` | Đã chạy `uv sync` trần hoặc `make install`: chạy lại `uv sync --group embed` |
| Tên sự kiện chỉ là tiêu đề bài báo | Thiếu mô hình ViT5: mục 5.1. Có mô hình rồi thì worker tự đặt lại |
| API: `No files found … silver/*/*.jsonl` | Không đọc được kho Silver: xem hai lựa chọn ở mục 4 |
| Web: `styleText` hoặc `Cannot find … @rolldown/binding-…` | Node cũ hơn 20.19. Nâng Node, rồi chạy lại `npm ci` trong `apps/web` |
| Web báo "Chưa có kết quả pipeline sự kiện" (503) | Máy mới cài: chờ worker xong vòng đầu. Đã lâu vẫn vậy: kiểm `EVENTS_BACKEND=db`, và worker có chạy không |
| Có bài mới nhưng web không có sự kiện mới | Worker bị bỏ do thiếu RAM: chạy một vòng worker bằng tay |
| Trang chủ hiện giờ cũ | Mới có ít báo cào xong, xem mục 11, phần Web và API |
| Crawler không bật, thiếu `CRAWLER_USER_AGENT` | Thêm biến vào `.env` |
| Mở `localhost:5173` từ Windows không được khi chạy trong WSL | Dùng `make up`, đừng dùng `make dev` |
| Báo cổng đang bị dùng | Còn tiến trình cũ: `down`, hoặc tắt tiến trình đang giữ cổng |
| `make up` trong WSL báo `$'\r': command not found` | Repo được clone bằng Git của Windows. Clone lại bên trong WSL |
| Windows in lỗi `UnicodeEncodeError` | `$env:PYTHONUTF8 = "1"` rồi chạy lại |
| Hỏi đáp "chưa sẵn sàng" | Qdrant chưa bật, hoặc thiếu biến `RAG_*` trong `.env` |
| Hỏi đáp chờ rất lâu rồi lỗi | GPU Modal đang khởi động. Hỏi lại sau vài phút |
| Hỏi đáp lỗi `generation_not_finished` | Câu trả lời dài hơn `max_output_tokens` trong `configs/rag.yaml` |
| Máy treo, tràn bộ nhớ | Xem mục 11, phần Máy ít RAM |

## 13. Chạy test

```bash
make test          # Windows: uv run --group embed pytest -q ; uv run --group embed ruff check src apps tests
```

Test dùng dữ liệu mẫu, không cần khoá và không gọi mạng. Đặt `TEST_DATABASE_URL` trong `.env` thì chạy thêm phần cần Postgres (mỗi test tự tạo rồi xoá một DB tạm);
không đặt thì phần đó tự bỏ qua.

Bốn test đang lỗi sẵn trên `dev`, không liên quan pipeline: hai test đường dẫn trong `tests/lake/test_reader.py` (chỉ lỗi trên Windows) và hai test
`test_live_overview_*` trong `tests/api/test_live_api.py`.
