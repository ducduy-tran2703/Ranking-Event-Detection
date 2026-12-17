"""Chấm phần B (giai đoạn 4): B-Cubed trên bộ gán nhãn theo cụm + số đo vận hành, đọc từ lịch sử phát lại."""
from datetime import datetime, timedelta

import numpy as np
import pytest

from eventrank.evaluation import streaming_eval as SE

T0 = datetime.fromisoformat("2026-12-06T08:00:00+07:00")


def H(h):
    return T0 + timedelta(hours=h)


# (article_id, cycle, cluster_id, status) — khung phát lại chỉ ghi dòng khi trạng thái của bài đổi
ROWS = [("a", 1, "c1", "assigned"), ("b", 1, None, "pending"), ("b", 2, "c2", "assigned"), ("b", 3, "c1", "assigned"),
        ("c", 2, "c2", "assigned"), ("d", 3, None, "pending"), ("c", 4, "c3", "assigned"), ("c", 5, "c1", "assigned")]


def test_trang_thai_cuoi_moi_bai_bai_chua_gan_thanh_cum_mot_bai():
    tl = SE.timelines(ROWS)
    assert SE.final_assignment(tl) == {"a": "c1", "b": "c1", "c": "c1", "d": "s-d"}


def test_so_lan_doi_su_kien_khong_tinh_lan_gan_dau():
    ch = SE.churn(SE.timelines(ROWS))
    assert ch == {"n_moves": 3, "articles_moved": 2, "n_articles": 4}   # b: c2→c1; c: c2→c3→c1


def test_bcubed_kem_ci_va_so_ghep_cap():
    gold = {"a": "g1", "b": "g1", "c": "g2", "d": "g2"}
    perfect = SE.score({"a": "x", "b": "x", "c": "y", "d": "y"}, gold, list(gold), n_boot=200)
    assert perfect["f1"] == 1.0 and perfect["ci"] == (1.0, 1.0)
    merged = SE.score({"a": "x", "b": "x", "c": "x", "d": "x"}, gold, list(gold), n_boot=200)
    assert merged["precision"] == pytest.approx(0.5) and merged["recall"] == pytest.approx(1.0)
    d, lo, _ = SE.paired(perfect, merged)
    assert d == pytest.approx(1 - 2 * 0.5 / 1.5) and lo > 0


def test_cung_trong_so_bootstrap_khi_so_ghep_cap():
    gold = {f"a{i}": f"g{i // 3}" for i in range(30)}
    a = SE.score({k: v for k, v in gold.items()}, gold, list(gold), n_boot=100, seed=5)
    b = SE.score({k: "x" for k in gold}, gold, list(gold), n_boot=100, seed=5)
    assert np.array_equal(a["_weights"], b["_weights"])


def test_do_tre_phat_hien_tu_luc_cum_vang_co_bao_thu_hai():
    rows = [("a", 1, "c1", "assigned"), ("b", 2, "c2", "assigned"), ("b", 3, "c1", "assigned"),
            ("x", 1, "c9", "assigned"), ("y", 1, "c8", "assigned")]
    gold = {"a": "g1", "b": "g1", "x": "g2", "y": "g2"}
    published = {"a": H(0), "b": H(1), "x": H(0), "y": H(0.5)}
    source = {"a": "vnexpress", "b": "tuoitre", "x": "nhandan", "y": "qdnd"}
    cycle_at = {1: H(1), 2: H(2), 3: H(3)}
    lat = SE.detection_latency(SE.timelines(rows), gold, published, source, cycle_at)
    assert lat["n"] == 2 and lat["n_detected"] == 1
    assert lat["hours"] == {"g1": pytest.approx(2.0)}                      # báo thứ hai lúc H(1), gộp ở chu kỳ 3 = H(3)


def test_thoi_gian_chay_bo_chu_ky_init():
    cyc = [{"kind": "init", "elapsed_seconds": 50.0}, {"kind": "replay", "elapsed_seconds": 1.0},
           {"kind": "replay", "elapsed_seconds": 3.0}, {"kind": "replay", "elapsed_seconds": 2.0}]
    rt = SE.runtime(cyc)
    assert rt["n_cycles"] == 3 and rt["median_s"] == 2.0 and rt["total_s"] == 6.0


def test_phan_cum_tai_mot_chu_ky_chi_gom_bai_da_gan_den_luc_do():
    tl = SE.timelines(ROWS)
    assert SE.assignment_at(tl, 2) == {"a": "c1", "b": "c2", "c": "c2"}       # b chờ ở chu kỳ 1; d chưa đến
    assert SE.assignment_at(tl, 4) == {"a": "c1", "b": "c1", "c": "c3"}       # d vẫn chờ → không có mặt
    assert SE.assignment_at(tl, 0) == {}


def test_ami_ari_la_so_do_phu_khong_kem_ci():
    gold = {f"a{i}": f"g{i // 4}" for i in range(40)}
    perfect = SE.ami_ari({k: "p" + v for k, v in gold.items()}, gold, list(gold))
    assert perfect == {"ami": pytest.approx(1.0), "ari": pytest.approx(1.0)}
    merged = SE.ami_ari({k: "x" for k in gold}, gold, list(gold))
    assert merged["ari"] == pytest.approx(0.0) and merged["ami"] == pytest.approx(0.0, abs=1e-9)
