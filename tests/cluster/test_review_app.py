"""Chạy thử app duyệt (Cluster/review_app.py) bằng Streamlit AppTest trên thư mục tạm: không mạng, không đụng data/."""
import csv
import json
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[2] / "Cluster/review_app.py")


@pytest.fixture
def sets(tmp_path, monkeypatch):
    d = tmp_path / "demo"
    d.mkdir()
    arts = [{"article_id": f"a{i}", "title": t, "sapo": "", "source": "DANTRI", "published_at": f"2026-12-03T0{i}:00:00+07:00"}
            for i, t in enumerate(["Bão số 3 đổ bộ", "Bão số 3 gây mưa", "Giá vàng hôm nay"], 1)]
    (d / "articles.jsonl").write_text("".join(json.dumps(a, ensure_ascii=False) + "\n" for a in arts), encoding="utf-8")
    with open(d / "labels.csv", "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([("cluster_id", "article_id"), ("c1", "a1"), ("c1", "a2"), ("c2", "a3")])
    monkeypatch.setenv("EVENTRANK_TEST_SETS", str(tmp_path))
    return d


def test_mo_app_hien_cum_dau_va_duyet_xong_thi_luu(sets):
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert any("c1" in m.value for m in at.markdown)
    next(b for b in at.button if "đã duyệt xong" in b.label).click().run()
    assert not at.exception
    with open(sets / "labels_reviewed.csv", encoding="utf-8-sig") as f:
        assert {r["cluster_id"] for r in csv.DictReader(f) if r["reviewed"] == "1"} == {"c1"}
    assert any("Không còn cụm" in i.value for i in at.info)       # cụm ≥ 2 bài duy nhất đã duyệt


def test_khong_hien_o_cham_khi_de_xuat_khong_co_cot_newsworthy(sets):
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception and len(at.radio) == 1               # chỉ có bộ lọc "Hiện" ở thanh bên


def test_cham_muc_dang_dua_tin_luu_ngay(sets):
    with open(sets / "labels.csv", "w", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerows([("cluster_id", "article_id", "newsworthy"), ("c1", "a1", ""), ("c1", "a2", ""),
                                 ("c2", "a3", "")])
    at = AppTest.from_file(APP, default_timeout=30).run()
    radio = next(r for r in at.radio if "Mức đáng đưa tin" in r.label)
    radio.set_value("2").run()
    assert not at.exception
    with open(sets / "labels_reviewed.csv", encoding="utf-8-sig") as f:
        assert {r["cluster_id"]: r["newsworthy"] for r in csv.DictReader(f)} == {"c1": "2", "c2": ""}


def _set_with_neighbour(d):
    arts = [json.loads(line) for line in (d / "articles.jsonl").read_text(encoding="utf-8").splitlines()]
    arts.append({"article_id": "a4", "title": "Bão số 3 làm đổ cây", "sapo": "", "source": "tuoitre",
                 "published_at": "2026-12-03T05:00:00+07:00"})
    (d / "articles.jsonl").write_text("".join(json.dumps(a, ensure_ascii=False) + "\n" for a in arts), encoding="utf-8")
    with open(d / "labels.csv", "a", encoding="utf-8", newline="") as f:
        csv.writer(f).writerow(("c4", "a4"))


def _reviewed(d):
    with open(d / "labels_reviewed.csv", encoding="utf-8-sig") as f:
        return {r["article_id"]: r["cluster_id"] for r in csv.DictReader(f)}


def test_goi_y_bai_giong_va_keo_vao_cum_dang_xem(sets):
    _set_with_neighbour(sets)
    at = AppTest.from_file(APP, default_timeout=30).run()
    assert not at.exception
    assert any("Bão số 3 làm đổ cây" in m.value for m in at.markdown)       # bài lẻ giống được gợi ý
    assert not any(b.key and b.key.startswith("merge::") for b in at.button)  # bài lẻ: chỉ có nút kéo bài
    next(b for b in at.button if b.key and b.key.startswith("pull::") and b.key.endswith("::a4")).click().run()
    assert not at.exception
    assert _reviewed(sets)["a4"] == "c1"


def test_gop_ca_cum_giong_vao_cum_dang_xem(sets):
    _set_with_neighbour(sets)
    arts = (sets / "articles.jsonl").read_text(encoding="utf-8")
    (sets / "articles.jsonl").write_text(arts + json.dumps(
        {"article_id": "a5", "title": "Cây đổ sau bão", "sapo": "", "source": "vnexpress",
         "published_at": "2026-12-03T06:00:00+07:00"}, ensure_ascii=False) + "\n", encoding="utf-8")
    with open(sets / "labels.csv", "a", encoding="utf-8", newline="") as f:
        csv.writer(f).writerow(("c4", "a5"))                      # cụm giống có 2 bài → có nút gộp cả cụm
    at = AppTest.from_file(APP, default_timeout=30).run()
    next(b for b in at.button if b.key and b.key.startswith("merge::") and b.key.endswith("::a4")).click().run()
    assert not at.exception
    assert _reviewed(sets)["a4"] == _reviewed(sets)["a5"] == "c1"


def test_loc_bai_le_chua_duyet(sets):
    at = AppTest.from_file(APP, default_timeout=30).run()
    at.sidebar.radio[0].set_value("Bài lẻ chưa duyệt").run()
    assert not at.exception
    assert any("c2" in m.value and "1 bài" in m.value for m in at.markdown)
