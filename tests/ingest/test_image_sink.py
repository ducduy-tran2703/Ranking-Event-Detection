"""Ghi ảnh bài vào Postgres (`image_sink`) + lệnh `ingest images …` (`images_cli`). Không gọi mạng
(httpx.MockTransport, sleep giả). Cần TEST_DATABASE_URL (tự skip khi thiếu)."""
import json
from datetime import UTC, datetime

import httpx
import pytest

from eventrank.ingest import cli, contract, image_sink, images_cli, sink
from eventrank.ingest.fetch import PoliteClient
from eventrank.ingest.images import ArticleImage

NOW = datetime(2026, 9, 20, tzinfo=UTC)
UA = "PBL-EventLake/0.1 (nghien cuu sinh vien; +mailto:nhom@example.com)"


def seed(conn, n=3, source="tuoitre"):
    sink.sync_sources(conn, [{"source": source, "display_name": source, "enabled": False}])
    arts = [contract.validate_article(
        {"url": f"https://{source}.vn/bai-{i}.htm", "source": source, "category": "Thời sự", "title": f"Bài {i}",
         "sapo": "Sapo.", "author": None, "published_at": f"2026-09-1{i}T07:00:00+07:00",
         "content_text": "Nội dung " * 100}, known_sources={source}, now=NOW) for i in range(n)]
    sink.upsert_articles(conn, arts, via="import_jsonl")
    return [a.article_id for a in arts]


def imgs(*names):
    return [ArticleImage(position=i, url=f"https://cdn.vn/{n}.jpg", caption=f"Chú thích {n}", alt=None)
            for i, n in enumerate(names)]


def rows(conn, aid):
    return conn.execute("SELECT position, url, caption FROM article_images WHERE article_id = %s ORDER BY position",
                        (aid,)).fetchall()


def test_replace_idempotent_va_khong_cham_articles(pg_conn):
    aid = seed(pg_conn)[0]
    before = pg_conn.execute("SELECT content_hash, updated_at FROM articles WHERE article_id = %s",
                             (aid,)).fetchone()
    assert image_sink.replace_article_images(pg_conn, aid, imgs("a", "b"), "bronze") == 2
    first = rows(pg_conn, aid)
    assert image_sink.replace_article_images(pg_conn, aid, imgs("a", "b"), "bronze") == 2
    assert rows(pg_conn, aid) == first == [(0, "https://cdn.vn/a.jpg", "Chú thích a"),
                                           (1, "https://cdn.vn/b.jpg", "Chú thích b")]
    # thay bằng danh sách khác: ảnh cũ bị xoá hết
    image_sink.replace_article_images(pg_conn, aid, [{"url": "https://cdn.vn/c.jpg"}], "crawler")
    assert rows(pg_conn, aid) == [(0, "https://cdn.vn/c.jpg", None)]
    scan = pg_conn.execute("SELECT method, n_images, status, extractor_version FROM article_image_scans "
                           "WHERE article_id = %s", (aid,)).fetchone()
    assert scan == ("crawler", 1, "ok", "images-1")
    assert pg_conn.execute("SELECT count(*) FROM article_image_scans").fetchone()[0] == 1
    assert pg_conn.execute("SELECT content_hash, updated_at FROM articles WHERE article_id = %s",
                           (aid,)).fetchone() == before


def test_lan_quet_loi_khong_xoa_anh_da_co_va_bo_url_xau(pg_conn):
    aid = seed(pg_conn)[0]
    image_sink.replace_article_images(pg_conn, aid, [{"url": "http://khong-https.vn/x.jpg"},
                                                     {"url": "https://cdn.vn/a.jpg"},
                                                     {"url": "https://cdn.vn/a.jpg"}], "page")
    assert rows(pg_conn, aid) == [(0, "https://cdn.vn/a.jpg", None)]           # đánh lại position, bỏ trùng
    image_sink.replace_article_images(pg_conn, aid, [], "page", "failed", "HTTP 500")
    assert rows(pg_conn, aid) == [(0, "https://cdn.vn/a.jpg", None)]
    assert pg_conn.execute("SELECT status, error, n_images FROM article_image_scans").fetchone() == \
        ("failed", "HTTP 500", 1)
    with pytest.raises(ValueError):
        image_sink.replace_article_images(pg_conn, aid, [], "khac")


def test_xoa_bai_xoa_anh_theo(pg_conn):
    aid = seed(pg_conn)[0]
    image_sink.replace_article_images(pg_conn, aid, imgs("a"), "bronze")
    pg_conn.execute("DELETE FROM articles WHERE article_id = %s", (aid,))
    assert pg_conn.execute("SELECT count(*) FROM article_images").fetchone()[0] == 0
    assert pg_conn.execute("SELECT count(*) FROM article_image_scans").fetchone()[0] == 0


def test_from_bronze_chi_bai_trong_db_va_bo_bai_da_quet(pg_conn, tmp_path):
    ids = seed(pg_conn, n=3)
    folder = tmp_path / "bronze" / "tuoitre"
    folder.mkdir(parents=True)
    page = ('<html><body><div data-role="content" class="detail-content"><figure>'
            '<img src="https://cdn2.tuoitre.vn/thumb_w/730/a/{n}.jpg"/><figcaption>C {n}</figcaption></figure>'
            '</div></body></html>')
    (folder / f"{ids[0]}.json").write_text(json.dumps({"url": "https://tuoitre.vn/bai-0.htm",
                                                       "raw_html": page.format(n=0)}), encoding="utf-8")
    (folder / f"{ids[1]}.json").write_text(json.dumps({"url": "https://tuoitre.vn/bai-1.htm", "raw_html": ""}),
                                           encoding="utf-8")
    (folder / f"{'f' * 64}.json").write_text(json.dumps({"url": "x", "raw_html": page.format(n=9)}),
                                             encoding="utf-8")
    c = images_cli.scan_bronze(pg_conn, tmp_path, ["tuoitre"], log=lambda m: None)
    assert (c["scanned"], c["with_images"], c["images"], c["no_html"], c["not_in_db"]) == (2, 1, 1, 1, 1)
    assert rows(pg_conn, ids[0]) == [(0, "https://cdn2.tuoitre.vn/thumb_w/730/a/0.jpg", "C 0")]
    again = images_cli.scan_bronze(pg_conn, tmp_path, ["tuoitre"], log=lambda m: None)
    assert (again["scanned"], again["skipped"]) == (0, 2)
    st = {r["source"]: r for r in image_sink.status_rows(pg_conn)}["tuoitre"]
    assert (st["n_articles"], st["n_scanned"], st["n_with_images"], st["n_no_html"], st["n_images"]) == (3, 2, 1, 1, 1)
    assert "tuoitre" in images_cli.format_status(image_sink.status_rows(pg_conn))


class _Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def _client(routes):
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        r = routes.get(str(req.url))
        return r if r is not None else httpx.Response(404)

    clock = _Clock()
    return PoliteClient(UA, transport=httpx.MockTransport(handler), clock=clock, sleep=clock.sleep), seen


def test_fetch_pages_ghi_anh_404_la_failed_khong_tai_lai(pg_conn):
    ids = seed(pg_conn, n=3)
    page = ('<html><head><meta property="og:image" content="https://cdn2.tuoitre.vn/og.jpg"/></head><body>'
            '<div data-role="content" class="detail-content"><figure><img src="https://cdn2.tuoitre.vn/a/1.jpg"/>'
            '</figure></div></body></html>')
    og_only = page.replace('<figure><img src="https://cdn2.tuoitre.vn/a/1.jpg"/></figure>', "<p>chữ</p>")
    client, seen = _client({"https://tuoitre.vn/bai-2.htm": httpx.Response(200, text=page),
                            "https://tuoitre.vn/bai-1.htm": httpx.Response(200, text=og_only)})
    with client:
        c = images_cli.fetch_pages(pg_conn, "tuoitre", client, log=lambda m: None)
    assert (c["fetched"], c["with_images"], c["images"], c["gone"]) == (3, 2, 2, 1)
    assert rows(pg_conn, ids[2]) == [(0, "https://cdn2.tuoitre.vn/a/1.jpg", None)]
    assert rows(pg_conn, ids[1]) == [(0, "https://cdn2.tuoitre.vn/og.jpg", None)]     # og:image dự phòng
    assert pg_conn.execute("SELECT status, error, method FROM article_image_scans WHERE article_id = %s",
                           (ids[0],)).fetchone() == ("failed", "HTTP 404", "page")
    n_before = len(seen)
    client2, seen2 = _client({})
    with client2:
        c2 = images_cli.fetch_pages(pg_conn, "tuoitre", client2, log=lambda m: None)
    assert c2["fetched"] == 0 and seen2 == [] and n_before == 4                # 3 trang + robots.txt


def test_fetch_pages_dung_khi_bao_chan(pg_conn):
    seed(pg_conn, n=3)
    forbidden = httpx.Response(403)
    client, seen = _client({f"https://tuoitre.vn/bai-{i}.htm": forbidden for i in range(3)})
    with client:
        c = images_cli.fetch_pages(pg_conn, "tuoitre", client, log=lambda m: None)
    assert c["blocked"] == 1
    # 403 đầu: không ghi dòng quét (lần sau thử lại); 403 thứ hai liên tiếp → DomainBlocked → dừng
    assert (c["forbidden"], c["failed"]) == (1, 0)
    assert pg_conn.execute("SELECT count(*) FROM article_image_scans").fetchone()[0] == 0
    assert len([u for u in seen if "bai-" in u]) == 2


def test_cli_images_status(pg_conn, pg_url, monkeypatch, capsys):
    seed(pg_conn)
    monkeypatch.setenv("EVENTRANK_TEST_DB", pg_url)
    assert cli.main(["images", "status", "--db-env", "EVENTRANK_TEST_DB"]) == 0
    assert "tuoitre" in capsys.readouterr().out


def test_fetch_pages_retry_failed_quet_lai_bai_failed(pg_conn):
    ids = seed(pg_conn, n=2)
    image_sink.replace_article_images(pg_conn, ids[0], [], "page", "failed", "HTTP 503")
    image_sink.replace_article_images(pg_conn, ids[1], [{"url": "https://cdn.vn/x.jpg"}], "bronze")
    page = ('<html><body><div data-role="content" class="detail-content"><figure>'
            '<img src="https://cdn2.tuoitre.vn/a/0.jpg"/></figure></div></body></html>')
    client, _ = _client({"https://tuoitre.vn/bai-0.htm": httpx.Response(200, text=page)})
    with client:
        assert images_cli.fetch_pages(pg_conn, "tuoitre", client, log=lambda m: None)["fetched"] == 0
        c = images_cli.fetch_pages(pg_conn, "tuoitre", client, retry_failed=True, log=lambda m: None)
    assert (c["fetched"], c["images"]) == (1, 1)                      # chỉ bài failed, không đụng bài ok
    assert rows(pg_conn, ids[0]) == [(0, "https://cdn2.tuoitre.vn/a/0.jpg", None)]
    assert rows(pg_conn, ids[1]) == [(0, "https://cdn.vn/x.jpg", None)]
