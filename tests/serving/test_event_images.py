"""Ảnh đại diện sự kiện + ảnh bài trên API (`serving.article_images`, `DbEventStore._load_images`, apps/api/main.py).

Run tí hon của tests/serving/test_db_import.make_run nạp vào DB tạm, đặt similarity bằng tay rồi chèn ảnh. Cần
TEST_DATABASE_URL (tự skip khi thiếu).
"""
import hashlib

import pytest
from fastapi.testclient import TestClient

from apps.api.main import create_app
from eventrank.ingest import image_sink
from eventrank.serving import article_images, db_import, db_store
from eventrank.serving import store as ES
from tests.serving.test_db_import import EVENTS, PUBLIC, make_run

WINDOW = ES.parse_hide_window(ES.DEFAULT_HIDE_WINDOW)


def aid(i):
    host = {s: h for s, h in (("tuoitre", "tuoitre.vn"), ("vnexpress", "vnexpress.net"))}
    src = next(s for *_, xs in EVENTS for k, _, s in xs if k == i)
    return hashlib.sha256(f"https://{host[src]}/bai-{i}.htm".encode()).hexdigest()


def put(conn, i, *names):
    image_sink.replace_article_images(conn, aid(i), [{"url": f"https://cdn.vn/{i}-{n}.jpg", "caption": f"C{i}{n}",
                                                      "alt": None} for n in names], "bronze")


@pytest.fixture
def loaded(pg_conn, tmp_path):
    d, eid, _ = make_run(tmp_path, pg_conn)
    db_import.import_run(pg_conn, d, embeddings=d / "emb.npz", log=lambda s: None)
    # "pub": bài 1 (medoid) 0.90 có ảnh, bài 2 0.95 có 2 ảnh, bài 3 0.99 KHÔNG ảnh → chọn ảnh đầu của bài 2
    for i, sim in ((1, 0.90), (2, 0.95), (3, 0.99), (4, None), (5, None), (8, None)):
        pg_conn.execute("UPDATE event_articles SET similarity = %s WHERE article_id = %s", (sim, aid(i)))
    put(pg_conn, 1, "a")
    put(pg_conn, 2, "a", "b")
    put(pg_conn, 4, "a")         # "sec": similarity NULL cả hai → bài medoid (4) thắng
    put(pg_conn, 5, "a")
    put(pg_conn, 8, "a")         # "one": sự kiện 1 bài, similarity NULL
    return eid


def test_chon_anh_bai_similarity_cao_nhat_co_anh(pg_conn, loaded):
    imgs = article_images.event_images(pg_conn)
    by_name = {ten: imgs.get(e) for ten, e in loaded.items()}
    assert by_name[PUBLIC] == {"url": "https://cdn.vn/2-a.jpg", "caption": "C2a", "alt": None, "article_id": aid(2),
                               "source": "tuoitre", "article_title": "Bài 2"}
    secret = next(t for t in loaded if t not in (PUBLIC, "Thông xe cầu ở Huế", "Giá xăng giảm từ chiều nay"))
    assert by_name[secret]["article_id"] == aid(4)
    assert by_name["Giá xăng giảm từ chiều nay"]["url"] == "https://cdn.vn/8-a.jpg"
    assert by_name["Thông xe cầu ở Huế"] is None                      # không bài nào có ảnh


def test_db_store_gan_anh_vao_tom_tat_va_xu_huong(pg_conn, loaded):
    ds = db_store.DbEventStore(pg_conn, WINDOW)
    assert ds.n_events_with_image == 3
    e = ds.events[loaded[PUBLIC]]
    assert e.summary()["image"]["url"] == "https://cdn.vn/2-a.jpg"
    items = ds.list_events(min_size=1, page_size=100)["items"]
    assert {i["event_id"]: (i["image"] or {}).get("url") for i in items}[loaded["Thông xe cầu ở Huế"]] is None
    for k in ds.trend:
        for row in ds.trending(k)["items"]:
            assert "image" in row


def test_chua_ap_012_thi_image_null(pg_conn, loaded):
    pg_conn.execute("DROP TABLE article_image_scans, article_images")
    ds = db_store.DbEventStore(pg_conn, WINDOW)
    assert all(e.image is None for e in ds.events.values())
    assert article_images.thumbnails(pg_conn, [aid(1)]) == {} and article_images.gallery(pg_conn, aid(1)) == []


def test_thumbnail_va_gallery(pg_conn, loaded):
    assert article_images.thumbnails(pg_conn, [aid(1), aid(2), aid(3)]) == {aid(1): "https://cdn.vn/1-a.jpg",
                                                                          aid(2): "https://cdn.vn/2-a.jpg"}
    assert [g["url"] for g in article_images.gallery(pg_conn, aid(2))] == ["https://cdn.vn/2-a.jpg",
                                                                           "https://cdn.vn/2-b.jpg"]


def test_api_tra_truong_anh(pg_conn, pg_url, loaded, store, monkeypatch):
    ds = db_store.DbEventStore(pg_conn, WINDOW)
    with TestClient(create_app(store, ds, db_url=pg_url, article_images_db=True)) as c:   # đóng pool khi xong
        _api_checks(c, loaded, monkeypatch)


def _api_checks(c, loaded, monkeypatch):
    page = c.get("/api/events", params={"min_size": 1, "page_size": 100}).json()
    imgs = {i["event_id"]: i["image"] for i in page["items"]}
    assert imgs[loaded[PUBLIC]]["url"] == "https://cdn.vn/2-a.jpg"
    assert imgs[loaded["Thông xe cầu ở Huế"]] is None
    detail = c.get(f"/api/events/{loaded[PUBLIC]}").json()
    assert detail["image"]["article_title"] == "Bài 2"
    assert {a["title"]: a["thumbnail_url"] for a in detail["bai"]} == {
        "Bài 1": "https://cdn.vn/1-a.jpg", "Bài 2": "https://cdn.vn/2-a.jpg", "Bài 3": None}
    tr = c.get("/api/trending").json()
    assert all("image" in i for i in tr["items"])

    # Bài Silver (fixture "b1"…) không có trong DB → thay hàm tra để kiểm phần ghép của API
    monkeypatch.setattr(article_images, "thumbnails", lambda conn, ids: {ids[0]: "https://cdn.vn/t.jpg"})
    monkeypatch.setattr(article_images, "gallery",
                        lambda conn, a: [{"url": "https://cdn.vn/g.jpg", "caption": "Chú thích", "alt": None}])
    items = c.get("/api/articles", params={"page_size": 5}).json()["items"]
    assert items[0]["thumbnail_url"] == "https://cdn.vn/t.jpg" and items[1]["thumbnail_url"] is None
    art = c.get(f"/api/articles/{items[0]['article_id']}").json()
    assert art["images"] == [{"url": "https://cdn.vn/g.jpg", "caption": "Chú thích", "alt": None}]


def test_api_khong_db_thi_khong_co_anh_va_khong_sap(store):
    c = TestClient(create_app(store))                          # mặc định test: tắt tra ảnh
    items = c.get("/api/articles", params={"page_size": 3}).json()["items"]
    assert items and all(i["thumbnail_url"] is None for i in items)
    assert c.get(f"/api/articles/{items[0]['article_id']}").json()["images"] == []
    with TestClient(create_app(store, db_url="postgresql://khong-co@127.0.0.1:1/x", article_images_db=True)) as c2:
        assert c2.get(f"/api/articles/{items[0]['article_id']}").json()["images"] == []
