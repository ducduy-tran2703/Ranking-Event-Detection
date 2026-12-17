"""P0 = gom cụm của worker dev (agglo average-linkage trên cửa sổ 48 h + reconcile giữ event_id) bọc thành Method."""
from __future__ import annotations

from experiments.news_event_streaming.methods.agglo_window import AggloWindow
from experiments.news_event_streaming.tests.test_methods import cycle, make

# Vector đơn vị trên mặt phẳng: cos(10°) = 0,985 ≥ 0,83 (cùng sự kiện); cos(40°) = 0,766 < 0,83; cos(90°) = 0.


def test_moi_bai_deu_co_su_kien_bai_giong_nhau_cung_id_qua_cac_chu_ky():
    m = make(AggloWindow, [("a", 0, 0), ("b", 1, 10), ("c", 2, 90), ("d", 3, 5)])
    cycle(m, 1, "a", "b")
    assert m.assignments["a"] == m.assignments["b"]
    cycle(m, 2, "c")
    cycle(m, 3, "d")
    assert m.assignments["d"] == m.assignments["a"] != m.assignments["c"]
    assert not m.get_pending_articles()


def test_bai_moi_noi_hai_cum_thi_gop_su_kien_va_ghi_lineage():
    # a(0°) và b(40°) tách nhau; c(18°) tới: average-linkage {a,c} với b = 0,847 ≥ 0,83 → một cụm.
    m = make(AggloWindow, [("a", 0, 0), ("b", 1, 40), ("c", 2, 18)])
    cycle(m, 1, "a", "b")
    ea, eb = m.assignments["a"], m.assignments["b"]
    assert ea != eb
    cycle(m, 2, "c")
    assert m.assignments["a"] == m.assignments["b"] == m.assignments["c"] == ea   # hoà Jaccard → id nhỏ hơn giữ lại
    assert m.clusters[eb].close_reason == "merged" and eb not in m.active
    assert ("merge", eb, ea) in m.lineage
    assert {"b", "c"} <= m.changed_assignments


def test_bai_ngoai_cua_so_48h_khong_bi_gom_lai():
    m = make(AggloWindow, [("a", 0, 0), ("e", 60, 5)])
    cycle(m, 1, "a")
    cycle(m, 60, "e")
    assert m.assignments["e"] != m.assignments["a"]
    assert m.clusters[m.assignments["a"]].members == {"a"}
