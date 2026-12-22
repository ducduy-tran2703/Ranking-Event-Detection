"""Ảnh bài trong dịch vụ cào (`automation/pipeline.py`, `automation/db_sink.py`) — ca biên. Không mạng.

Bổ sung cho các test ảnh ở tests/test_automation_sink.py. Phần Postgres cần TEST_DATABASE_URL (tự skip khi thiếu).
"""
import threading
from unittest.mock import Mock

from automation import db_sink
from automation import pipeline as P
from automation.config import Settings
from automation.storage import read_json
from tests.test_automation_sink import BAOCHINHPHU_HTML, record, write_export

URL = "https://baochinhphu.vn/kinh-te/tin-anh-102261106080000000.htm"


def _process(tmp_path, html):
    from crawler.common_utils import compute_article_id

    pipeline = P.Pipeline(Settings(data_dir=tmp_path), threading.Event())
    key = compute_article_id(URL)
    client = Mock()
    client.get.return_value = Mock(text=html)
    result = pipeline.process_article("baochinhphu", key, {"url": URL, "category": "Kinh Tế"}, client)
    return result, pipeline, key


def test_tach_anh_no_thi_van_ra_clean_va_khong_co_khoa_images(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "extract_page_images", Mock(side_effect=RecursionError("cây quá sâu")))
    result, pipeline, key = _process(tmp_path, BAOCHINHPHU_HTML.format(body="Nội dung kiểm thử bài báo. " * 20))
    assert result == ("clean", None)
    for layer in ("silver", "clean_silver"):
        assert "images" not in read_json(pipeline.article_path(layer, "baochinhphu", key))


def test_bai_khong_anh_ghi_images_rong(tmp_path):
    html = BAOCHINHPHU_HTML.format(body="Nội dung kiểm thử bài báo. " * 20)
    html = html[:html.index("<figure")] + html[html.index("</figure>") + len("</figure>"):]
    result, pipeline, key = _process(tmp_path, html)
    assert result == ("clean", None)
    assert read_json(pipeline.article_path("clean_silver", "baochinhphu", key))["images"] == []


def test_article_images_khong_raw_html():
    assert P.article_images("baochinhphu", {"url": URL}) == []
    assert P.article_images("baochinhphu", {"raw_html": None, "url": None}) == []


def test_import_images_bo_ban_ghi_rac_va_export_sau_ghi_de(pg_conn, pg_url, tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", pg_url)
    a = record()
    b = record(url="https://tuoitre.vn/bai-hai-100261109105028590.htm")
    write_export(tmp_path, "job1", "tuoitre", [
        {**a, "images": [{"url": "https://cdn2.tuoitre.vn/cu.jpg"}]},
        {**b, "images": ["không phải dict", 42]},                            # rác → đếm lỗi, không sập
    ])
    write_export(tmp_path, "job2", "tuoitre", [{**a, "images": [{"url": "https://cdn2.tuoitre.vn/moi.jpg"},
                                                                {"url": "http://khong-https.vn/x.jpg"}]}])
    result = db_sink.import_pending(tmp_path, "tuoitre")
    assert result["images"] == {"articles": 1, "images": 1, "errors": 1}
    assert pg_conn.execute("SELECT url FROM article_images").fetchall() == [("https://cdn2.tuoitre.vn/moi.jpg",)]
    assert pg_conn.execute("SELECT count(*) FROM articles").fetchone()[0] == 2
    # export đã đánh dấu nhập → lần sau không nhập lại
    assert db_sink.import_pending(tmp_path, "tuoitre") is None


def test_import_images_bai_khong_vao_articles_thi_bo_qua(pg_conn, pg_url, tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", pg_url)
    bad = {**record(), "title": "", "images": [{"url": "https://cdn2.tuoitre.vn/a.jpg"}]}    # hợp đồng loại bài
    write_export(tmp_path, "job1", "tuoitre", [bad])
    result = db_sink.import_pending(tmp_path, "tuoitre")
    assert result["images"] == {"articles": 0, "images": 0, "errors": 0}
    assert pg_conn.execute("SELECT count(*) FROM article_images").fetchone()[0] == 0


def test_db_chua_ap_012_van_nhap_bai(pg_conn, pg_url, tmp_path, monkeypatch):
    pg_conn.execute("DROP TABLE article_image_scans, article_images")
    monkeypatch.setenv("DATABASE_URL", pg_url)
    write_export(tmp_path, "job1", "tuoitre", [{**record(), "images": [{"url": "https://cdn2.tuoitre.vn/a.jpg"}]}])
    result = db_sink.import_pending(tmp_path, "tuoitre")
    assert result["inserted"] == 1 and "skipped" in result["images"]


def test_import_images_loi_bat_ngo_khong_lam_hong_nhap_bai(pg_conn, pg_url, tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", pg_url)
    monkeypatch.setattr(db_sink, "import_images", Mock(side_effect=OSError("đĩa đầy")))
    write_export(tmp_path, "job1", "tuoitre", [{**record(), "images": [{"url": "https://cdn2.tuoitre.vn/a.jpg"}]}])
    result = db_sink.import_pending(tmp_path, "tuoitre")
    assert result["inserted"] == 1 and result["images"] == {"error": "OSError: đĩa đầy"}
