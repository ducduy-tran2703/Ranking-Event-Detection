"""Ca biên của ghi ảnh (`image_sink`), migration 012 và lệnh `ingest images …` (`images_cli`).

Không mạng (httpx.MockTransport, đồng hồ giả). Cần TEST_DATABASE_URL (tự skip khi thiếu). Bổ sung cho
tests/ingest/test_image_sink.py. Ca đang SAI so với đặc tả: `xfail(strict=True)`.
"""
import json

import httpx
import psycopg
import pytest

from eventrank.ingest import cli, image_sink, images_cli
from eventrank.ingest.fetch import PoliteClient
from eventrank.ingest.images import EXTRACTOR_VERSION, ArticleImage
from tests.ingest.test_image_sink import UA, _Clock, seed

PAGE = ('<html><head><meta property="og:image" content="https://cdn2.tuoitre.vn/og.jpg"/></head><body>'
        '<div data-role="content" class="detail-content">{}</div></body></html>')


def fig(n):
    return f'<figure><img src="https://cdn2.tuoitre.vn/thumb_w/730/a/{n}.jpg"/><figcaption>C {n}</figcaption></figure>'


def scans(conn):
    return conn.execute("SELECT article_id, method, n_images, status FROM article_image_scans "
                        "ORDER BY article_id").fetchall()


def all_images(conn):
    return conn.execute("SELECT article_id, position, url, caption, alt FROM article_images "
                        "ORDER BY article_id, position").fetchall()


# ---------------------------------------------------------------------- migration 012: ràng buộc
_IMG = "INSERT INTO article_images (article_id, position, url) VALUES (%s, {}, '{}')"
_SCAN = ("INSERT INTO article_image_scans (article_id, method, extractor_version, status, n_images) "
         "VALUES (%s, '{}', 'v', '{}', {})")


@pytest.mark.parametrize("sql", [
    _IMG.format(0, "http://cdn.vn/a.jpg"), _IMG.format(0, "HTTPS://cdn.vn/a.jpg"), _IMG.format(-1, "https://cdn.vn/a.jpg"),
    _SCAN.format("tay", "ok", 0), _SCAN.format("bronze", "xong", 0), _SCAN.format("bronze", "ok", -1),
])
def test_012_check_constraint(pg_conn, sql):
    aid = seed(pg_conn, n=1)[0]
    with pytest.raises(psycopg.errors.CheckViolation):
        pg_conn.execute(sql, (aid,))


def test_012_fk_bai_khong_ton_tai_va_pk_trung(pg_conn):
    aid = seed(pg_conn, n=1)[0]
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        pg_conn.execute("INSERT INTO article_images (article_id, position, url) VALUES (%s, 0, 'https://c.vn/a.jpg')",
                        ("f" * 64,))
    pg_conn.execute("INSERT INTO article_images (article_id, position, url) VALUES (%s, 0, 'https://c.vn/a.jpg')",
                    (aid,))
    with pytest.raises(psycopg.errors.UniqueViolation):
        pg_conn.execute("INSERT INTO article_images (article_id, position, url) VALUES (%s, 0, 'https://c.vn/b.jpg')",
                        (aid,))


def test_on_delete_cascade_chi_xoa_anh_cua_bai_bi_xoa(pg_conn):
    a, b, _ = seed(pg_conn, n=3)
    image_sink.replace_article_images(pg_conn, a, [{"url": "https://cdn.vn/a1.jpg"}, {"url": "https://cdn.vn/a2.jpg"}],
                                      "bronze")
    image_sink.replace_article_images(pg_conn, b, [{"url": "https://cdn.vn/b1.jpg"}], "page")
    pg_conn.execute("DELETE FROM articles WHERE article_id = %s", (a,))
    assert [r[0] for r in all_images(pg_conn)] == [b]
    assert [r[0] for r in scans(pg_conn)] == [b]


# ---------------------------------------------------------------------- replace_article_images
def test_replace_dau_vao_hon_hop_dict_va_dataclass_danh_lai_position(pg_conn):
    aid = seed(pg_conn, n=1)[0]
    n = image_sink.replace_article_images(pg_conn, aid, [
        ArticleImage(position=7, url="https://cdn.vn/a.jpg", caption="", alt=""),      # '' → NULL
        {"url": None},
        {"url": "javascript:alert(1)"},
        {"url": "//cdn.vn/b.jpg", "caption": "Cb", "alt": "Ab"},                     # //cdn → https
        {"url": "https://cdn.vn/a.jpg", "caption": "trùng"},
    ], "crawler")
    assert n == 2
    assert all_images(pg_conn) == [(aid, 0, "https://cdn.vn/a.jpg", None, None),
                                   (aid, 1, "https://cdn.vn/b.jpg", "Cb", "Ab")]


def test_replace_rong_xoa_anh_cu_va_ghi_quet_0_anh(pg_conn):
    aid = seed(pg_conn, n=1)[0]
    image_sink.replace_article_images(pg_conn, aid, [{"url": "https://cdn.vn/a.jpg"}], "bronze")
    assert image_sink.replace_article_images(pg_conn, aid, [], "bronze") == 0
    assert all_images(pg_conn) == []
    assert scans(pg_conn) == [(aid, "bronze", 0, "ok")]


def test_replace_toi_da_30_va_loi_dai_bi_cat(pg_conn):
    aid = seed(pg_conn, n=1)[0]
    assert image_sink.replace_article_images(pg_conn, aid, [{"url": f"https://cdn.vn/{i}.jpg"} for i in range(40)],
                                             "bronze") == 30
    assert [r[1] for r in all_images(pg_conn)] == list(range(30))
    image_sink.replace_article_images(pg_conn, aid, [], "page", "failed", "x" * 2000)
    err, n = pg_conn.execute("SELECT error, n_images FROM article_image_scans").fetchone()
    assert len(err) == 500 and n == 30                    # lần lỗi không xoá ảnh, n_images = số ảnh còn giữ


def test_no_html_khong_xoa_anh_da_co(pg_conn):
    aid = seed(pg_conn, n=1)[0]
    image_sink.replace_article_images(pg_conn, aid, [{"url": "https://cdn.vn/a.jpg"}], "crawler")
    image_sink.replace_article_images(pg_conn, aid, [{"url": "https://cdn.vn/BO-QUA.jpg"}], "bronze", "no_html")
    assert [r[2] for r in all_images(pg_conn)] == ["https://cdn.vn/a.jpg"]
    assert scans(pg_conn) == [(aid, "bronze", 1, "no_html")]


def test_status_sai_bi_tu_choi_truoc_khi_ghi(pg_conn):
    aid = seed(pg_conn, n=1)[0]
    with pytest.raises(ValueError):
        image_sink.replace_article_images(pg_conn, aid, [], "bronze", "xong")
    assert scans(pg_conn) == []


def test_loi_giua_chung_rollback_ca_transaction(pg_conn, monkeypatch):
    aid = seed(pg_conn, n=1)[0]
    image_sink.replace_article_images(pg_conn, aid, [{"url": "https://cdn.vn/cu.jpg"}], "bronze")
    # URL lọt qua _clean nhưng bị CHECK chặn (giả lập) → DELETE đã chạy phải được hoàn tác
    monkeypatch.setattr(image_sink, "normalize_url", lambda u, base=None: u)
    with pytest.raises(psycopg.errors.CheckViolation):
        image_sink.replace_article_images(pg_conn, aid, [{"url": "http://cdn.vn/moi.jpg"}], "page")
    assert [r[2] for r in all_images(pg_conn)] == ["https://cdn.vn/cu.jpg"]
    assert scans(pg_conn) == [(aid, "bronze", 1, "ok")]


def test_replace_url_scheme_chu_hoa(pg_conn):
    aid = seed(pg_conn, n=1)[0]
    assert image_sink.replace_article_images(pg_conn, aid, [{"url": "HTTPS://cdn.vn/a.jpg"}], "crawler") == 1
    assert all_images(pg_conn)[0][2] == "https://cdn.vn/a.jpg"


def test_khong_doi_content_hash_updated_at_ca_khi_upsert_bai_lai(pg_conn):
    aid = seed(pg_conn, n=1)[0]
    before = pg_conn.execute("SELECT content_hash, updated_at FROM articles").fetchone()
    for method in ("bronze", "page", "crawler"):
        image_sink.replace_article_images(pg_conn, aid, [{"url": f"https://cdn.vn/{method}.jpg"}], method)
    assert pg_conn.execute("SELECT content_hash, updated_at FROM articles").fetchone() == before
    # nạp lại đúng bài đó (không đổi nội dung) → ảnh vẫn còn
    seed(pg_conn, n=1)
    assert len(all_images(pg_conn)) == 1


# ---------------------------------------------------------------------- from-bronze
def _bronze(root, aid, html, url="https://tuoitre.vn/x.htm", source="tuoitre"):
    folder = root / "bronze" / source
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{aid}.json").write_text(json.dumps({"url": url, "raw_html": html}), encoding="utf-8")


def test_from_bronze_hai_lan_idempotent_va_rescan(pg_conn, tmp_path):
    ids = seed(pg_conn, n=3)
    _bronze(tmp_path, ids[0], PAGE.format(fig(0) + fig(1)))
    _bronze(tmp_path, ids[1], PAGE.format("<p>không ảnh</p>"))             # → og:image dự phòng
    _bronze(tmp_path, ids[2], PAGE.format(fig(2)))
    quiet = {"log": lambda m: None}
    c1 = images_cli.scan_bronze(pg_conn, tmp_path, ["tuoitre"], **quiet)
    snap = (all_images(pg_conn), scans(pg_conn))
    assert (c1["scanned"], c1["with_images"], c1["images"]) == (3, 3, 4)
    c2 = images_cli.scan_bronze(pg_conn, tmp_path, ["tuoitre"], **quiet)
    assert (c2["scanned"], c2["skipped"], c2["images"]) == (0, 3, 0)
    assert (all_images(pg_conn), scans(pg_conn)) == snap
    c3 = images_cli.scan_bronze(pg_conn, tmp_path, ["tuoitre"], rescan=True, **quiet)
    assert (c3["scanned"], c3["images"]) == (3, 4)
    assert all_images(pg_conn) == snap[0]
    assert pg_conn.execute("SELECT count(*), count(DISTINCT extractor_version) FROM article_image_scans").fetchone() \
        == (3, 1)


def test_from_bronze_json_hong_va_tach_loi_thi_failed_chay_tiep(pg_conn, tmp_path, monkeypatch):
    ids = seed(pg_conn, n=3)
    folder = tmp_path / "bronze" / "tuoitre"
    folder.mkdir(parents=True)
    (folder / f"{ids[0]}.json").write_text("{hỏng", encoding="utf-8")
    _bronze(tmp_path, ids[1], PAGE.format("BOOM"))
    _bronze(tmp_path, ids[2], PAGE.format(fig(2)))
    real = images_cli.extract_page_images

    def flaky(source, html, url):
        if "BOOM" in html:
            raise RuntimeError("parser nổ")
        return real(source, html, url)

    monkeypatch.setattr(images_cli, "extract_page_images", flaky)
    c = images_cli.scan_bronze(pg_conn, tmp_path, ["tuoitre"], log=lambda m: None)
    assert (c["scanned"], c["failed"], c["images"]) == (3, 2, 1)
    st = {r[0]: r[3] for r in scans(pg_conn)}
    assert st == {ids[0]: "failed", ids[1]: "failed", ids[2]: "ok"}
    assert "RuntimeError" in pg_conn.execute("SELECT error FROM article_image_scans WHERE article_id = %s",
                                             (ids[1],)).fetchone()[0]


def test_from_bronze_limit_va_thu_muc_bao_khong_co(pg_conn, tmp_path):
    ids = seed(pg_conn, n=3)
    for i, aid in enumerate(ids):
        _bronze(tmp_path, aid, PAGE.format(fig(i)))
    c = images_cli.scan_bronze(pg_conn, tmp_path, ["vnexpress", "tuoitre"], limit=2, log=lambda m: None)
    assert c["scanned"] == 2 and len(scans(pg_conn)) == 2


def test_cli_from_bronze_thieu_thu_muc_bronze_bao_loi(pg_conn, pg_url, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("EVENTRANK_TEST_DB", pg_url)
    monkeypatch.setenv("CRAWLER_DATA_DIR", str(tmp_path))
    assert cli.main(["images", "from-bronze", "--db-env", "EVENTRANK_TEST_DB"]) == 1
    assert "bronze" in capsys.readouterr().err


def test_cli_thieu_bang_012_bao_loi_ro(pg_conn, pg_url, monkeypatch, capsys):
    pg_conn.execute("DROP TABLE article_image_scans, article_images")
    monkeypatch.setenv("EVENTRANK_TEST_DB", pg_url)
    assert cli.main(["images", "status", "--db-env", "EVENTRANK_TEST_DB"]) == 1
    assert "012" in capsys.readouterr().err


# ---------------------------------------------------------------------- fetch-pages
def _client(handler):
    clock = _Clock()
    seen: list[str] = []

    def h(req):
        seen.append(str(req.url))
        return handler(req)

    return PoliteClient(UA, transport=httpx.MockTransport(h), clock=clock, sleep=clock.sleep), seen, clock


def test_fetch_pages_limit_moi_nhat_truoc_gian_cach_2s(pg_conn):
    seed(pg_conn, n=3)
    client, seen, clock = _client(lambda r: httpx.Response(200, text=PAGE.format(fig(9))))
    with client:
        c = images_cli.fetch_pages(pg_conn, "tuoitre", client, limit=2, log=lambda m: None)
    assert c["fetched"] == 2
    pages = [u for u in seen if "bai-" in u]
    assert pages == ["https://tuoitre.vn/bai-2.htm", "https://tuoitre.vn/bai-1.htm"]     # published_at DESC
    assert clock.t >= 2 * 2.0                              # robots + 2 trang cùng domain → ≥ 2 lần chờ 2 s
    assert [u for _, u in image_sink.unscanned_articles(pg_conn, "tuoitre")] == ["https://tuoitre.vn/bai-0.htm"]


def test_fetch_pages_bo_qua_bai_da_quet_bang_bronze(pg_conn, tmp_path):
    ids = seed(pg_conn, n=2)
    image_sink.replace_article_images(pg_conn, ids[0], [], "bronze", "no_html")     # đã quét (dù 0 ảnh)
    client, seen, _ = _client(lambda r: httpx.Response(200, text=PAGE.format(fig(1))))
    with client:
        c = images_cli.fetch_pages(pg_conn, "tuoitre", client, log=lambda m: None)
    assert c["fetched"] == 1 and [u for u in seen if "bai-" in u] == ["https://tuoitre.vn/bai-1.htm"]


def test_fetch_pages_chuyen_huong_dung_url_cuoi_lam_base(pg_conn):
    seed(pg_conn, n=1)

    def handler(req):
        if req.url.path == "/bai-0.htm":
            return httpx.Response(301, headers={"location": "https://tuoitre.vn/moi/bai-0.htm"})
        if req.url.path == "/moi/bai-0.htm":
            return httpx.Response(200, text=PAGE.format('<figure><img src="anh-tuong-doi.jpg"/></figure>'))
        return httpx.Response(404)

    client, _, _ = _client(handler)
    with client:
        images_cli.fetch_pages(pg_conn, "tuoitre", client, log=lambda m: None)
    assert [r[2] for r in all_images(pg_conn)] == ["https://tuoitre.vn/moi/anh-tuong-doi.jpg"]


def test_fetch_pages_robots_cam_thi_dung_ngay_khong_ghi_gi(pg_conn):
    seed(pg_conn, n=3)

    def handler(req):
        if req.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /\n")
        raise AssertionError("không được tải trang khi robots cấm")

    client, seen, _ = _client(handler)
    with client:
        c = images_cli.fetch_pages(pg_conn, "tuoitre", client, log=lambda m: None)
    assert c["blocked"] == 1 and c["fetched"] == 0 and scans(pg_conn) == []
    assert seen == ["https://tuoitre.vn/robots.txt"]


def test_fetch_pages_trang_loi_5xx_ghi_failed_chay_tiep(pg_conn):
    seed(pg_conn, n=2)

    def handler(req):
        if req.url.path == "/bai-1.htm":
            return httpx.Response(503)
        if req.url.path == "/bai-0.htm":
            return httpx.Response(200, text=PAGE.format(fig(0)))
        return httpx.Response(404)

    client, _, _ = _client(handler)
    with client:
        c = images_cli.fetch_pages(pg_conn, "tuoitre", client, log=lambda m: None)
    assert (c["failed"], c["with_images"]) == (1, 1)
    assert sorted(r[3] for r in scans(pg_conn)) == ["failed", "ok"]


def test_cmd_fetch_pages_bao_chan_thoat_ma_2(pg_conn, pg_url, monkeypatch, capsys):
    seed(pg_conn, n=3)
    clock = _Clock()

    def handler(req):
        return httpx.Response(404) if req.url.path == "/robots.txt" else httpx.Response(403)

    monkeypatch.setattr(images_cli, "PoliteClient", lambda: PoliteClient(
        UA, transport=httpx.MockTransport(handler), clock=clock, sleep=clock.sleep))
    monkeypatch.setenv("EVENTRANK_TEST_DB", pg_url)
    assert cli.main(["images", "fetch-pages", "--source", "tuoitre", "--db-env", "EVENTRANK_TEST_DB"]) == 2
    assert "KHÔNG tìm cách vượt chặn" in capsys.readouterr().err
    # chạy lại: cả bài 403 lẻ đầu tiên lẫn bài bị DomainBlocked đều KHÔNG bị ghi là đã quét → còn được thử lại sau
    # (sửa 02/12 theo test_403_dau_tien_khong_danh_dau_vinh_vien: 403 lẻ không còn ghi failed vĩnh viễn; trước là 2)
    assert len(image_sink.unscanned_articles(pg_conn, "tuoitre")) == 3


def test_403_dau_tien_khong_danh_dau_vinh_vien(pg_conn):
    seed(pg_conn, n=3)
    client, _, _ = _client(lambda r: httpx.Response(404) if r.url.path == "/robots.txt" else httpx.Response(403))
    with client:
        images_cli.fetch_pages(pg_conn, "tuoitre", client, log=lambda m: None)
    assert len(image_sink.unscanned_articles(pg_conn, "tuoitre")) == 3


def test_extractor_version_ghi_vao_lan_quet(pg_conn):
    aid = seed(pg_conn, n=1)[0]
    image_sink.replace_article_images(pg_conn, aid, [], "bronze")
    assert pg_conn.execute("SELECT extractor_version FROM article_image_scans").fetchone()[0] == EXTRACTOR_VERSION
