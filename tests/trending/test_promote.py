"""Luật nâng cụm ứng viên thành sự kiện có trễ hai ngưỡng (docs/nghien-cuu-danh-gia-gom-cum.md mục 3)."""
from datetime import datetime, timedelta

import pytest

from eventrank.trending import promote as P
from eventrank.trending import score as S

RULE = P.Rule(min_sources_eff=2.0, burst_min=1.0, score_up=3.0, score_down=1.0, quiet_hours=6.0)
CFG = {**S.DEFAULTS, "min_so_bai": 1}
B = [1.0] * 24


def _row(n_hd=1.0, van_toc=0.5, score=0.5):
    return {"n_nguon_hd": n_hd, "van_toc": van_toc, "score": score}


def _a(eid, t, source):
    return {"event_id": eid, "ts": datetime.fromisoformat(t).timestamp(), "source": source, "title": f"{eid} {source} {t}"}


def T(s):
    return datetime.fromisoformat(s)


def test_nang_hang_khi_du_nguon_hieu_dung_va_bung_no():
    assert P.decide(False, _row(n_hd=2.0, van_toc=1.2), 0.0, RULE) is True


def test_mot_nguon_bung_no_khong_du_tru_khi_diem_vuot_nguong_len():
    assert P.decide(False, _row(n_hd=1.0, van_toc=5.0, score=2.9), 0.0, RULE) is False
    assert P.decide(False, _row(n_hd=1.0, van_toc=5.0, score=3.0), 0.0, RULE) is True


def test_khong_phai_ung_vien_thi_khong_nang():
    assert P.decide(False, None, 10.0, RULE) is False


def test_tre_hai_nguong_giu_hang_giua_hai_nguong_va_chi_ha_khi_yen_du_lau():
    assert P.decide(True, _row(score=1.5), 0.0, RULE) is True               # giữa θ_xuống và θ_lên → giữ
    assert P.decide(True, _row(score=0.5), 2.0, RULE) is True               # dưới θ_xuống nhưng vừa có bài → giữ
    assert P.decide(True, None, 5.9, RULE) is True                          # hết ứng viên, chưa yên đủ quiet_hours
    assert P.decide(True, None, 6.0, RULE) is False


def test_nguong_khong_hop_le_thi_bao_loi():
    with pytest.raises(ValueError):
        P.Rule(min_sources_eff=2.0, burst_min=1.0, score_up=1.0, score_down=1.0, quiet_hours=6.0)
    with pytest.raises(ValueError):
        P.Rule(min_sources_eff=2.0, burst_min=1.0, score_up=3.0, score_down=1.0, quiet_hours=0.0)


def test_rule_tu_cau_hinh_thieu_nguong_thi_bao_loi_chua_chinh():
    with pytest.raises(ValueError, match="chưa chỉnh"):
        P.Rule.from_config({"min_sources_eff": 2.0, "quiet_hours": 6.0})


ARTS = [_a("E1", "2026-12-05T08:00:00+07:00", "vnexpress"), _a("E1", "2026-12-05T08:30:00+07:00", "tuoitre"),
        _a("E1", "2026-12-05T09:00:00+07:00", "thanhnien"), _a("E2", "2026-12-05T08:10:00+07:00", "nhandan")]
HOURS = [T("2026-12-05T08:00:00+07:00") + timedelta(hours=h) for h in range(20)]


def test_chuoi_theo_gio_nang_mot_lan_giu_den_khi_yen_roi_ha():
    out = P.series(S.EventIndex(ARTS), HOURS, CFG, B, RULE)
    e1 = [r for r in out if r["event_id"] == "E1"]
    events = [(r["t"], r["event"]) for r in e1 if r["event"]]
    assert [e for _, e in events] == ["promote", "demote"]                  # không nhấp nháy
    up, down = events[0][0], events[1][0]
    assert up == T("2026-12-05T09:00:00+07:00")                             # 2 báo + bùng nổ ở mốc 9h
    assert down - T("2026-12-05T09:00:00+07:00") >= timedelta(hours=RULE.quiet_hours)
    assert not any(r["event"] for r in out if r["event_id"] == "E2")        # một báo, một bài: không nâng


def test_chuoi_theo_gio_khong_ro_ri_tuong_lai():
    future = [_a("E2", "2026-12-05T15:00:00+07:00", "tuoitre"), _a("E2", "2026-12-05T15:10:00+07:00", "vnexpress")]
    base = P.series(S.EventIndex(ARTS), HOURS, CFG, B, RULE)
    more = P.series(S.EventIndex(ARTS + future), HOURS, CFG, B, RULE)
    cut = T("2026-12-05T15:00:00+07:00")
    keep = lambda rows: [(r["t"], r["event_id"], r["promoted"], r["event"]) for r in rows if r["t"] < cut]
    assert keep(base) == keep(more)


def test_xep_hang_chi_gom_su_kien_da_nang_theo_diem():
    out = P.series(S.EventIndex(ARTS), HOURS, CFG, B, RULE)
    at9 = [r for r in out if r["t"] == T("2026-12-05T09:00:00+07:00") and r["promoted"]]
    assert [(r["event_id"], r["rank"]) for r in at9] == [("E1", 1)]
