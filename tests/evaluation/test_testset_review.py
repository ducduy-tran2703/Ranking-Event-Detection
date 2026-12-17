"""Lõi của app duyệt tập test (Cluster/review_app.py): đọc, sửa cụm, lưu, nhật ký. Không mạng, không R2."""
import csv
import json

import pytest

from eventrank.evaluation import testset_review as tr


def _write_set(d, labels, extra_articles=()):
    arts = [
        {"article_id": "a1", "title": "Bão số 3 đổ bộ", "sapo": "Gió giật cấp 12", "source": "DANTRI",
         "published_at": "2026-12-03T08:00:00+07:00", "url": "https://x/1"},
        {"article_id": "a2", "title": "Bão số 3 gây mưa lớn", "sapo": "", "source": "nhandan",
         "published_at": "2026-12-03T09:00:00+07:00"},
        {"article_id": "a3", "title": "Giá vàng hôm nay", "sapo": "Vàng tăng", "source": "qdnd",
         "published_at": "2026-12-03T07:00:00+07:00"},
        {"article_id": "a4", "title": "Tổng hợp tin sáng", "sapo": "Nhiều tin", "source": "qdnd",
         "published_at": "2026-12-03T10:00:00+07:00"},
        *extra_articles,
    ]
    with open(d / "articles.jsonl", "w", encoding="utf-8") as f:
        f.writelines(json.dumps(a, ensure_ascii=False) + "\n" for a in arts)
    with open(d / "labels.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cluster_id", "article_id"])
        w.writerows(labels)
    return d


@pytest.fixture
def ts(tmp_path):
    return _write_set(tmp_path, [("c1", "a1"), ("c1", "a2"), ("c2", "a3"), ("c3", "a4")])


def test_nap_bai_va_nhan_de_xuat_khi_chua_duyet(ts):
    s = tr.load(ts)
    assert s.assign == {"a1": "c1", "a2": "c1", "a3": "c2", "a4": "c3"}
    assert s.articles["a1"]["source"] == "dantri"            # tên nguồn viết hoa trong dữ liệu thật → chữ thường
    assert s.reviewed_clusters == set()


def test_cum_xep_theo_gio_bai_dau_kem_kich_thuoc(ts):
    s = tr.load(ts)
    assert [(c.cluster_id, c.size) for c in tr.clusters(s)] == [("c2", 1), ("c1", 2), ("c3", 1)]


def test_chuyen_bai_sang_cum_khac_va_ghi_nhat_ky(ts):
    s = tr.load(ts)
    tr.move(s, ["a2"], "c2")
    assert s.assign["a2"] == "c2"
    assert s.log[-1][1:] == ("move", "a2", "c1", "c2")


def test_tao_cum_moi_tu_bai_chon_khong_trung_id_cu(ts):
    s = tr.load(ts)
    cid = tr.new_cluster(s, ["a1"])
    assert cid not in {"c1", "c2", "c3"}
    assert s.assign["a1"] == cid and s.assign["a2"] == "c1"


def test_gop_cum_chuyen_het_bai_va_xoa_cum_nguon(ts):
    s = tr.load(ts)
    tr.merge(s, "c2", "c1")
    assert {a for a, c in s.assign.items() if c == "c1"} == {"a1", "a2", "a3"}
    assert "c2" not in {c.cluster_id for c in tr.clusters(s)}


def test_danh_dau_loai_va_khong_chac(ts):
    s = tr.load(ts)
    tr.set_status(s, ["a4"], "x")
    tr.set_status(s, ["a3"], "u")
    assert s.status == {"a4": "x", "a3": "u"}
    tr.set_status(s, ["a3"], "")
    assert s.status == {"a4": "x"}
    with pytest.raises(ValueError):
        tr.set_status(s, ["a3"], "z")


def test_khong_chuyen_vao_cum_khong_ton_tai(ts):
    s = tr.load(ts)
    with pytest.raises(KeyError):
        tr.move(s, ["a1"], "khong-co")


def test_luu_roi_nap_lai_giu_moi_thay_doi(ts):
    s = tr.load(ts)
    tr.move(s, ["a2"], "c2")
    tr.set_status(s, ["a4"], "x")
    tr.mark_reviewed(s, "c2")
    tr.save(s)
    s2 = tr.load(ts)
    assert s2.assign["a2"] == "c2" and s2.status == {"a4": "x"} and s2.reviewed_clusters == {"c2"}
    # labels.csv (đề xuất gốc) không bị ghi đè
    with open(ts / "labels.csv", encoding="utf-8-sig") as f:
        assert ("c1", "a2") in {(r["cluster_id"], r["article_id"]) for r in csv.DictReader(f)}
    with open(ts / "review_log.csv", encoding="utf-8-sig") as f:
        assert [r["action"] for r in csv.DictReader(f)] == ["move", "status", "reviewed"]


def test_luu_lan_hai_khong_ghi_lap_nhat_ky(ts):
    s = tr.load(ts)
    tr.move(s, ["a2"], "c2")
    tr.save(s)
    tr.save(s)
    with open(ts / "review_log.csv", encoding="utf-8-sig") as f:
        assert len(list(csv.DictReader(f))) == 1


def test_bai_co_trong_articles_nhung_thieu_nhan_thanh_cum_mot_bai(tmp_path):
    extra = [{"article_id": "a5", "title": "Tin lẻ", "sapo": "", "source": "vnexpress",
              "published_at": "2026-12-03T11:00:00+07:00"}]
    s = tr.load(_write_set(tmp_path, [("c1", "a1"), ("c1", "a2"), ("c2", "a3"), ("c3", "a4")], extra))
    assert s.assign["a5"] not in {"c1", "c2", "c3"}


def test_nhan_tro_toi_bai_khong_co_thi_bao_loi(tmp_path):
    with pytest.raises(ValueError, match="a9"):
        tr.load(_write_set(tmp_path, [("c1", "a1"), ("c1", "a9")]))


def test_muc_thay_doi_so_voi_de_xuat_bang_bcubed(ts):
    s = tr.load(ts)
    assert tr.change_vs_proposal(s)["f1"] == pytest.approx(1.0)
    tr.move(s, ["a2"], "c2")
    ch = tr.change_vs_proposal(s)
    assert ch["f1"] < 1.0 and ch["n_moved"] == 1


def test_trang_thai_x_u_trong_de_xuat_duoc_nap_khi_chua_duyet(tmp_path):
    d = _write_set(tmp_path, [("c1", "a1"), ("c1", "a2"), ("c2", "a3"), ("c3", "a4")])
    with open(d / "labels.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cluster_id", "article_id", "status"])
        w.writerows([("c1", "a1", ""), ("c1", "a2", "u"), ("c2", "a3", ""), ("c3", "a4", "x")])
    assert tr.load(d).status == {"a2": "u", "a4": "x"}


def _proposal_with_newsworthy(d):
    """Bộ tháng 12: đề xuất của Claude có cột newsworthy (mức đáng đưa tin của cả cụm, lặp ở mỗi dòng)."""
    with open(d / "labels.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cluster_id", "article_id", "status", "newsworthy"])
        w.writerows([("c1", "a1", "", "2"), ("c1", "a2", "", "2"), ("c2", "a3", "", "0"), ("c3", "a4", "x", "")])
    return d


def test_chi_bat_cham_muc_dang_dua_tin_khi_de_xuat_co_cot_newsworthy(ts):
    assert tr.load(ts).rates_newsworthy is False             # VIMS, tập vàng 14–15/09: không chấm
    s = tr.load(_proposal_with_newsworthy(ts))
    assert s.rates_newsworthy is True
    assert {v.cluster_id: v.newsworthy for v in tr.clusters(s)} == {"c1": "2", "c2": "0", "c3": ""}


def test_cham_muc_dang_dua_tin_luu_va_nap_lai_kem_nhat_ky(ts):
    s = tr.load(_proposal_with_newsworthy(ts))
    tr.set_newsworthy(s, "c1", "1")
    tr.save(s)
    s2 = tr.load(ts)
    assert {v.cluster_id: v.newsworthy for v in tr.clusters(s2)}["c1"] == "1"
    assert s2.rates_newsworthy is True
    with open(ts / "review_log.csv", encoding="utf-8-sig") as f:
        assert [(r["action"], r["from"], r["to"]) for r in csv.DictReader(f)] == [("newsworthy", "c1:2", "c1:1")]


def test_muc_dang_dua_tin_khong_hop_le_hoac_cum_khong_ton_tai_thi_bao_loi(ts):
    s = tr.load(_proposal_with_newsworthy(ts))
    with pytest.raises(ValueError):
        tr.set_newsworthy(s, "c1", "3")
    with pytest.raises(KeyError):
        tr.set_newsworthy(s, "c9", "1")


def test_gop_cum_giu_muc_cua_cum_dich_cum_tach_moi_chua_cham(ts):
    s = tr.load(_proposal_with_newsworthy(ts))
    tr.merge(s, "c2", "c1")
    cid = tr.new_cluster(s, ["a1"])
    got = {v.cluster_id: v.newsworthy for v in tr.clusters(s)}
    assert got["c1"] == "2" and got[cid] == "" and "c2" not in got


def test_ban_duyet_cu_khong_co_cot_newsworthy_van_nap_duoc(ts):
    d = _proposal_with_newsworthy(ts)
    with open(d / "labels_reviewed.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cluster_id", "article_id", "status", "reviewed"])
        w.writerows([("c1", "a1", "", "1"), ("c1", "a2", "", "1"), ("c2", "a3", "", ""), ("c3", "a4", "x", "")])
    s = tr.load(d)
    assert s.rates_newsworthy is True and s.reviewed_clusters == {"c1"}
    assert {v.cluster_id: v.newsworthy for v in tr.clusters(s)} == {"c1": "2", "c2": "0", "c3": ""}


# ---- Gợi ý bài/cụm gần giống (TF-IDF trên tiêu đề + sapo, KHÔNG dùng mô hình đang so) ----

BAO_KHAC = {"article_id": "a5", "title": "Bão số 3 làm đổ cây", "sapo": "Gió giật mạnh do bão số 3",
            "source": "tuoitre", "published_at": "2026-12-03T11:00:00+07:00"}


@pytest.fixture
def ts5(tmp_path):
    return _write_set(tmp_path, [("c1", "a1"), ("c1", "a2"), ("c2", "a3"), ("c3", "a4"), ("c4", "a5")], [BAO_KHAC])


def test_goi_y_bai_giong_ngoai_cum_xep_giam_dan(ts5):
    s = tr.load(ts5)
    got = tr.similar(s, "c1", min_sim=0.1)
    assert got and got[0].article_id == "a5" and got[0].cluster_id == "c4" and got[0].cluster_size == 1
    assert all(n.cluster_id != "c1" for n in got)                    # không gợi ý bài của chính cụm
    assert [n.sim for n in got] == sorted((n.sim for n in got), reverse=True)
    assert "a3" not in {n.article_id for n in got}                   # giá vàng không liên quan


def test_nguong_cao_va_gioi_han_so_goi_y(ts5):
    s = tr.load(ts5)
    assert tr.similar(s, "c1", min_sim=0.99) == []
    assert len(tr.similar(s, "c1", min_sim=0.0, k=2)) == 2


def test_goi_y_theo_nhan_hien_tai_sau_khi_chuyen_bai(ts5):
    s = tr.load(ts5)
    tr.move(s, ["a5"], "c1")
    assert "a5" not in {n.article_id for n in tr.similar(s, "c1", min_sim=0.0)}
    assert tr.similar(s, "c1", min_sim=0.0)[0].cluster_size >= 1


def test_goi_y_cho_cum_khong_ton_tai_thi_bao_loi(ts5):
    with pytest.raises(KeyError):
        tr.similar(tr.load(ts5), "khong-co")


# --- bổ sung bài vào tập đã có (cào thêm một báo) ---------------------------------------------------------

_NEW = [
    {"article_id": "d1", "title": "Bão số 3 quần thảo miền Trung", "sapo": "Mưa lớn", "source": "dantri",
     "published_at": "2026-12-03T08:30:00+07:00"},
    {"article_id": "d2", "title": "Học bổng cho sinh viên", "sapo": "", "source": "dantri",
     "published_at": "2026-12-03T11:00:00+07:00"},
]


def test_them_bai_vao_tap_chua_duyet_ghi_noi_tiep_de_xuat(ts):
    added = tr.add_articles(ts, _NEW, {"d1": "c1", "d2": "s_d2"})
    assert added == 2
    s = tr.load(ts)
    assert s.assign["d1"] == "c1" and s.assign["d2"] == "s_d2"
    assert s.proposal["a1"] == "c1"                                   # dòng đề xuất cũ giữ nguyên
    assert not (ts / tr.REVIEWED).exists()                            # chưa duyệt thì không tạo bản duyệt


def test_them_bai_vao_tap_da_duyet_bo_danh_dau_cum_nhan_them(ts):
    s = tr.load(ts)
    tr.mark_reviewed(s, "c1")
    tr.mark_reviewed(s, "c2")
    tr.save(s)
    tr.add_articles(ts, _NEW, {"d1": "c1", "d2": "s_d2"})
    s = tr.load(ts)
    assert s.assign["d1"] == "c1" and s.assign["d2"] == "s_d2"
    assert "c1" not in s.reviewed_clusters                            # cụm có bài mới → duyệt lại
    assert "c2" in s.reviewed_clusters                                # cụm không đổi giữ dấu đã duyệt
    assert _log_has(ts, "add", "d1", "c1")


def _log_has(d, action, aid, to):
    with open(d / tr.LOG, encoding="utf-8-sig") as f:
        return any(r["action"] == action and r["article_id"] == aid and r["to"] == to for r in csv.DictReader(f))


def test_them_bai_da_co_thi_bo_qua(ts):
    tr.add_articles(ts, _NEW, {"d1": "c1", "d2": "s_d2"})
    assert tr.add_articles(ts, _NEW, {"d1": "c1", "d2": "s_d2"}) == 0
    with open(ts / "articles.jsonl", encoding="utf-8") as f:
        assert sum(1 for line in f if line.strip()) == 6


def test_them_bai_thieu_de_xuat_cum_thi_bao_loi(ts):
    with pytest.raises(ValueError):
        tr.add_articles(ts, _NEW, {"d1": "c1"})


def test_them_bai_kem_trang_thai_x_ghi_vao_de_xuat_va_ban_duyet(tmp_path):
    d = _write_set(tmp_path, [("c1", "a1"), ("c1", "a2"), ("c2", "a3"), ("c3", "a4")])
    with open(d / "labels.csv", "w", encoding="utf-8-sig", newline="") as f:      # đề xuất có cột status
        w = csv.writer(f)
        w.writerow(["cluster_id", "article_id", "status"])
        w.writerows([("c1", "a1", ""), ("c1", "a2", ""), ("c2", "a3", ""), ("c3", "a4", "x")])
    s = tr.load(d)
    tr.save(s)
    tr.add_articles(d, _NEW, {"d1": "c1", "d2": "s_d2"}, status_of={"d2": "x"})
    s = tr.load(d)
    assert s.status.get("d2") == "x" and "d1" not in s.status
    assert s.status.get("a4") == "x"
    with open(d / "labels.csv", encoding="utf-8-sig") as f:
        assert {r["article_id"]: r["status"] for r in csv.DictReader(f)}["d2"] == "x"
