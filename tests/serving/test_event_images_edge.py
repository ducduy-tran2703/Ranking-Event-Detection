"""Ca biên của ảnh đại diện sự kiện (`serving.article_images.EVENT_IMAGE_SQL`, `DbEventStore`) và hợp đồng API.

Dùng run tí hon của tests/serving/test_db_import.make_run: "pub" = bài 1 (medoid), 2, 3; "sec" = 4 (medoid), 5;
"rej" = 6 (medoid), 7; "one" = 8. Cần TEST_DATABASE_URL cho phần Postgres (tự skip khi thiếu).
"""
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from apps.api import schemas
from apps.api.main import create_app
from eventrank.ingest import image_sink
from eventrank.serving import article_images, db_import, db_store
from eventrank.serving import store as ES
from tests.serving.test_db_import import PUBLIC, make_run
from tests.serving.test_event_images import aid

WINDOW = ES.parse_hide_window(ES.DEFAULT_HIDE_WINDOW)
ROOT = Path(__file__).resolve().parents[2]
REJ, ONE = "Thông xe cầu ở Huế", "Giá xăng giảm từ chiều nay"


@pytest.fixture
def ev(pg_conn, tmp_path):
    """Run đã nạp, CHƯA có ảnh nào; trả {khoá ngắn: event_id}."""
    d, eid, _ = make_run(tmp_path, pg_conn)
    db_import.import_run(pg_conn, d, embeddings=d / "emb.npz", log=lambda s: None)
    sec = next(t for t in eid if t not in (PUBLIC, REJ, ONE))
    return {"pub": eid[PUBLIC], "sec": eid[sec], "rej": eid[REJ], "one": eid[ONE]}


def sim(conn, **by_article):
    for i, s in by_article.items():
        conn.execute("UPDATE event_articles SET similarity = %s WHERE article_id = %s", (s, aid(int(i[1:]))))


def img(conn, i, *names):
    image_sink.replace_article_images(conn, aid(i), [{"url": f"https://cdn.vn/{i}-{n}.jpg"} for n in names], "bronze")


def chosen(conn, key_to_eid):
    got = article_images.event_images(conn)
    return {k: (got[e]["article_id"] if e in got else None) for k, e in key_to_eid.items()}


def test_khong_co_anh_nao_thi_moi_su_kien_null(pg_conn, ev):
    assert article_images.event_images(pg_conn) == {}
    assert db_store.DbEventStore(pg_conn, WINDOW).n_events_with_image == 0


def test_similarity_bang_nhau_medoid_thang(pg_conn, ev):
    sim(pg_conn, a4=0.8, a5=0.8)
    img(pg_conn, 4, "x")
    img(pg_conn, 5, "x")
    assert chosen(pg_conn, ev)["sec"] == aid(4)


def test_similarity_bang_nhau_khong_medoid_bai_dang_som_nhat_thang(pg_conn, ev):
    sim(pg_conn, a4=0.8, a5=0.8)
    pg_conn.execute("UPDATE event_articles SET is_medoid = false WHERE event_id = %s", (ev["sec"],))
    pg_conn.execute("UPDATE articles SET published_at = published_at - interval '2 hours' WHERE article_id = %s",
                    (aid(5),))
    img(pg_conn, 4, "x")
    img(pg_conn, 5, "x")
    assert chosen(pg_conn, ev)["sec"] == aid(5)


def test_null_xep_sau_gia_tri_ke_ca_khi_null_la_medoid(pg_conn, ev):
    sim(pg_conn, a6=None, a7=0.05)
    img(pg_conn, 6, "x")
    img(pg_conn, 7, "x")
    assert chosen(pg_conn, ev)["rej"] == aid(7)


def test_tat_ca_null_thi_medoid_roi_dang_som(pg_conn, ev):
    sim(pg_conn, a1=None, a2=None, a3=None)
    img(pg_conn, 2, "x")
    img(pg_conn, 3, "x")
    assert chosen(pg_conn, ev)["pub"] == aid(2)              # bài 1 (medoid) không ảnh; 2 đăng trước 3
    img(pg_conn, 1, "x")
    assert chosen(pg_conn, ev)["pub"] == aid(1)


def test_bai_co_anh_similarity_thap_hon_bai_khong_anh_van_duoc_chon(pg_conn, ev):
    sim(pg_conn, a1=0.99, a2=0.10, a3=0.50)
    img(pg_conn, 2, "x")
    assert chosen(pg_conn, ev)["pub"] == aid(2)


def test_su_kien_mot_bai(pg_conn, ev):
    sim(pg_conn, a8=None)
    assert chosen(pg_conn, ev)["one"] is None
    img(pg_conn, 8, "a", "b")
    got = article_images.event_images(pg_conn)[ev["one"]]
    assert got == {"url": "https://cdn.vn/8-a.jpg", "caption": None, "alt": None, "article_id": aid(8),
                   "source": "tuoitre", "article_title": "Bài 8"}


def test_lay_anh_position_nho_nhat_khong_phai_url_nho_nhat(pg_conn, ev):
    pg_conn.execute("INSERT INTO article_images (article_id, position, url) VALUES (%s, 5, 'https://cdn.vn/a.jpg'), "
                    "(%s, 2, 'https://cdn.vn/z.jpg')", (aid(8), aid(8)))
    assert article_images.event_images(pg_conn)[ev["one"]]["url"] == "https://cdn.vn/z.jpg"


def test_bai_chuyen_su_kien_thi_anh_di_theo(pg_conn, ev):
    sim(pg_conn, a1=0.9, a2=0.95, a3=0.5, a6=0.9, a7=0.1)
    img(pg_conn, 2, "x")
    img(pg_conn, 7, "x")
    assert chosen(pg_conn, ev)["pub"] == aid(2) and chosen(pg_conn, ev)["rej"] == aid(7)
    pg_conn.execute("UPDATE event_articles SET event_id = %s, similarity = 0.99 WHERE article_id = %s",
                    (ev["rej"], aid(2)))
    after = chosen(pg_conn, ev)
    assert after["pub"] is None                               # bài 1, 3 không ảnh
    assert after["rej"] == aid(2)                             # 0.99 > 0.1


def test_su_kien_merged_hidden_khong_co_anh(pg_conn, ev):
    img(pg_conn, 8, "x")
    pg_conn.execute("UPDATE events SET status = 'hidden' WHERE event_id = %s", (ev["one"],))
    assert ev["one"] not in article_images.event_images(pg_conn)


def test_db_store_nap_lai_thay_anh_moi_va_bo_anh_da_xoa(pg_conn, ev):
    img(pg_conn, 8, "x")
    assert db_store.DbEventStore(pg_conn, WINDOW).events[ev["one"]].image["url"] == "https://cdn.vn/8-x.jpg"
    image_sink.replace_article_images(pg_conn, aid(8), [], "page")
    ds = db_store.DbEventStore(pg_conn, WINDOW)
    assert ds.events[ev["one"]].image is None and ds.n_events_with_image == 0


def test_api_hop_dong_anh_su_kien_va_bai(pg_conn, pg_url, ev, store):
    sim(pg_conn, a1=0.9, a2=0.95, a3=0.99)
    img(pg_conn, 2, "a", "b")
    image_sink.replace_article_images(pg_conn, aid(1), [{"url": "https://cdn.vn/1.jpg", "caption": "Chú thích",
                                                         "alt": "Alt"}], "page")
    ds = db_store.DbEventStore(pg_conn, WINDOW)
    keys = set(schemas.EventImage.model_fields)
    with TestClient(create_app(store, ds, db_url=pg_url, article_images_db=True)) as c:
        items = c.get("/api/events", params={"min_size": 1, "page_size": 100}).json()["items"]
        by = {i["event_id"]: i["image"] for i in items}
        assert set(by[ev["pub"]]) == keys and by[ev["pub"]]["url"] == "https://cdn.vn/2-a.jpg"
        assert by[ev["one"]] is None and by[ev["rej"]] is None
        d = c.get(f"/api/events/{ev['one']}").json()
        assert d["image"] is None and [a["thumbnail_url"] for a in d["bai"]] == [None]
        d = c.get(f"/api/events/{ev['pub']}").json()
        assert {a["title"]: a["thumbnail_url"] for a in d["bai"]} == {
            "Bài 1": "https://cdn.vn/1.jpg", "Bài 2": "https://cdn.vn/2-a.jpg", "Bài 3": None}
        tr = c.get("/api/trending").json()["items"]
        assert all(i["image"] is None or set(i["image"]) == keys for i in tr)
    # thẳng hàm gallery: đúng thứ tự, khoá đúng schema
    g = article_images.gallery(pg_conn, aid(2))
    assert [x["url"] for x in g] == ["https://cdn.vn/2-a.jpg", "https://cdn.vn/2-b.jpg"]
    assert set(g[0]) == set(schemas.ArticleImage.model_fields)
    assert article_images.gallery(pg_conn, aid(3)) == [] and article_images.thumbnails(pg_conn, []) == {}


def test_api_db_loi_giua_chung_tra_mac_dinh(pg_conn, pg_url, ev, store, monkeypatch):
    ds = db_store.DbEventStore(pg_conn, WINDOW)

    def boom(conn, *a):
        raise RuntimeError("DB hỏng")

    monkeypatch.setattr(article_images, "thumbnails", boom)
    monkeypatch.setattr(article_images, "gallery", boom)
    with TestClient(create_app(store, ds, db_url=pg_url, article_images_db=True)) as c:
        items = c.get("/api/articles", params={"page_size": 3}).json()["items"]
        assert items and all(i["thumbnail_url"] is None for i in items)
        assert c.get(f"/api/articles/{items[0]['article_id']}").json()["images"] == []
        assert all(a["thumbnail_url"] is None for a in c.get(f"/api/events/{ev['pub']}").json()["bai"])


# ---------------------------------------------------------------------- không cần Postgres
def test_backend_csv_image_null(store, tmp_path):
    from tests.api.test_events_api import make_run as make_csv_run

    events = ES.EventStore(make_csv_run(tmp_path), WINDOW)
    c = TestClient(create_app(store, events))
    items = c.get("/api/events", params={"min_size": 1, "page_size": 100}).json()["items"]
    assert items and all(i["image"] is None for i in items)
    assert c.get(f"/api/events/{items[0]['event_id']}").json()["image"] is None
    assert all(i["image"] is None for i in c.get("/api/trending").json()["items"])


def test_openapi_khop_file_sinh_tu_dong():
    """`make types` không tạo diff: openapi.json đã commit == app.openapi() hiện tại (đúng định dạng Makefile)."""
    from apps.api.main import app

    generated = json.dumps(app.openapi(), ensure_ascii=False, indent=2) + "\n"
    assert (ROOT / "apps/web/openapi.json").read_text(encoding="utf-8") == generated
    spec = app.openapi()["components"]["schemas"]
    assert {"EventImage", "ArticleImage"} <= set(spec)
    assert spec["ArticleSummary"]["properties"]["thumbnail_url"]["anyOf"][1] == {"type": "null"}
    assert spec["ArticleDetail"]["properties"]["images"]["default"] == []
    for name in ("EventSummary", "EventDetail", "TrendItem"):
        assert "EventImage" in json.dumps(spec[name]["properties"]["image"])
    schema_d_ts = (ROOT / "apps/web/src/api/schema.d.ts").read_text(encoding="utf-8")
    assert "EventImage: {" in schema_d_ts and "thumbnail_url?: string | null" in schema_d_ts


def test_db_khong_ket_noi_duoc_khong_lam_cham_moi_yeu_cau(store):
    import time

    with TestClient(create_app(store, db_url="postgresql://khong-co@127.0.0.1:1/x", article_images_db=True)) as c:
        c.get("/api/articles", params={"page_size": 3})                 # lần đầu được phép chậm (mở pool)
        t = time.perf_counter()
        r = c.get("/api/articles", params={"page_size": 3})
        assert r.status_code == 200 and all(i["thumbnail_url"] is None for i in r.json()["items"])
        assert time.perf_counter() - t < 1.0
