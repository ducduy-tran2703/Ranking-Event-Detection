"""Đánh giá luật nâng hạng kiểu "event surfacing" (Becker 2011): mỗi giờ top-k, P@k, NDCG@k, báo động giả, độ trễ."""
from datetime import datetime, timedelta

import numpy as np
import pytest

from eventrank.evaluation import promotion_eval as E
from eventrank.trending import score as S

T0 = datetime.fromisoformat("2026-12-06T08:00:00+07:00")


def H(h):
    return T0 + timedelta(hours=h)


def test_su_kien_du_doan_nhan_cum_vang_theo_da_so_bai_da_gan_nhan():
    article_gold = {"a1": "g1", "a2": "g1", "a3": "g2"}
    events = {"e1": ["a1", "a2", "a3"], "e2": ["a3", "x9"], "e3": ["x8"]}
    assert E.gold_map(events, article_gold) == {"e1": "g1", "e2": "g2", "e3": None}   # e3: không bài nào có nhãn


def test_pk_ndcg_bao_dong_gia_va_cum_bi_tach_chi_tinh_mot_lan():
    ev2gold = {"e1": "g1", "e1b": "g1", "e2": "g2", "e3": "g3", "e4": None}
    gain = {"g1": 2, "g2": 0, "g3": 1}
    pool = {H(0): {"g1", "g2", "g3"}}
    m = E.surfacing({H(0): ["e1", "e1b", "e4", "e2", "e3"]}, ev2gold, gain, pool, k=3)[0]
    # e4 chưa có nhãn → bỏ (danh sách rút gọn); e1b trùng cụm vàng g1 → tính như không liên quan; top-3: g1, g1(lặp), g2
    assert m["p_at_k"] == pytest.approx(1 / 3)
    assert m["false_alarm"] == pytest.approx(2 / 3)
    dcg = (2**2 - 1) / np.log2(2)
    ideal = (2**2 - 1) / np.log2(2) + (2**1 - 1) / np.log2(3)
    assert m["ndcg_at_k"] == pytest.approx(dcg / ideal)


def test_do_tre_tinh_tu_bai_dau_cua_cum_vang_den_gio_len_top_k():
    ev2gold = {"e1": "g1", "e2": "g2"}
    gain = {"g1": 2, "g2": 2}
    first = {"g1": H(0) - timedelta(minutes=30), "g2": H(0)}
    rankings = {H(0): ["e2"], H(1): ["e2"], H(2): ["e1", "e2"]}
    lat = E.latency(rankings, ev2gold, gain, first, k=10, level=2)
    assert lat["n"] == 2 and lat["n_surfaced"] == 2
    assert lat["hours"] == {"g1": pytest.approx(2.5), "g2": pytest.approx(0.0)}


def test_bootstrap_khoi_ghep_cap():
    a = np.array([0.5, 0.6, 0.7, 0.4, 0.5, 0.6])
    d, lo, hi = E.paired_block_bootstrap(a, a.copy(), block=2, n=500, seed=0)
    assert d == 0 and lo == 0 and hi == 0
    d, lo, hi = E.paired_block_bootstrap(a + 0.1, a, block=2, n=500, seed=0)
    assert d == pytest.approx(0.1) and lo > 0


def _a(eid, h, source):
    return {"event_id": eid, "ts": H(h).timestamp(), "source": source, "title": f"{eid} {source} {h}"}


def test_cac_baseline_bat_buoc():
    arts = ([_a("big", -0.1 * i, s) for i, s in enumerate(["vnexpress", "tuoitre", "thanhnien", "nhandan", "dantri"])]
            + [_a("pair", -0.5, "qdnd"), _a("pair", -0.2, "qdnd"), _a("solo", -0.3, "vietnamnet")])
    cfg = {**S.DEFAULTS, "min_so_bai": 1}
    r = E.baselines(S.EventIndex(arts), [H(0)], cfg, [1.0] * 24)
    assert set(r) == {"min2_bai", "min5_bai", "min2_bao", "tang_nhanh_nhat", "t2_topk"}
    assert r["min5_bai"][H(0)] == ["big"]
    assert "solo" not in r["min2_bai"][H(0)] and "pair" in r["min2_bai"][H(0)]
    assert r["min2_bao"][H(0)] == ["big"]                                   # pair: 2 bài nhưng một báo
    assert r["tang_nhanh_nhat"][H(0)][0] == "big"
    assert set(r["t2_topk"][H(0)]) == {"big", "pair", "solo"}


def test_xep_hang_theo_luong_cum_dich_ke_thua_trang_thai_nang_khi_su_kien_bi_gop():
    from eventrank.trending.promote import Rule

    cfg = {**S.DEFAULTS, "min_so_bai": 1}
    b = [1.0] * 24
    meta = {a: {"ts": H(-0.5).timestamp(), "source": s, "title": a}
            for a, s in (("a", "vnexpress"), ("b", "tuoitre"), ("c", "nhandan"), ("d", "qdnd"))}
    meta["z"] = {"ts": H(0.5).timestamp(), "source": "vnexpress", "title": "z"}
    rule = Rule(min_sources_eff=3, burst_min=0, score_up=1e9, score_down=1e8, quiet_hours=6)
    snaps = [(H(0), {"a": "e1", "b": "e1", "c": "e1", "d": "e9"}),
             (H(1), {"a": "e2", "b": "e2", "c": "e9", "d": "e9", "z": "e2"})]   # e1 tan: đa số bài sang e2 (id mới)
    ranks, ev2gold = E.streaming_rankings(snaps, meta, cfg, b, rule, {"a": "g1", "b": "g1", "c": "g1", "d": "g2"})
    k0, k1 = ranks["luat_nang_hang"][H(0)], ranks["luat_nang_hang"][H(1)]
    assert [ev2gold[k] for k in k0] == ["g1"]                    # e1 có 3 báo → nâng; e9 một báo → không
    # e2 chỉ còn 2 báo (< 3) nên tự nó KHÔNG đủ điều kiện nâng — vẫn được xếp vì kế thừa trạng thái nâng của e1
    assert [ev2gold[k] for k in k1] == ["g1"]
    assert len(ranks["min2_bai"][H(1)]) == 2                     # baseline: e2 (3 bài) và e9 (2 bài)
    assert k0[0] != k1[0]                                        # khoá theo (sự kiện, giờ): thành viên đổi theo giờ
