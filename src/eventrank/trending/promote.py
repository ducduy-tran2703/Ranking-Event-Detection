"""Nâng cụm ứng viên thành SỰ KIỆN, có trễ hai ngưỡng (docs/nghien-cuu-danh-gia-gom-cum.md mục 3).

Thay luật cứng "≥ 2 bài" (`min_so_bai`): mọi cụm vẫn là ứng viên; chỉ sự kiện đã nâng mới được xếp hạng trên bảng xu hướng.
Tại mốc t, với đặc trưng của `score.score_at` (chỉ dùng bài có published_at ≤ t):

    nâng  khi chưa nâng VÀ là ứng viên VÀ ( (n_nguon_hd ≥ min_sources_eff VÀ van_toc ≥ burst_min)  HOẶC  score ≥ score_up )
    hạ    khi đã nâng VÀ score < score_down VÀ đã quiet_hours giờ không có bài mới   (không còn là ứng viên → score = 0)

Hai ngưỡng (score_down < score_up) để sự kiện không bật tắt liên tục quanh một ngưỡng, như automaton bùng nổ của
Kleinberg (2002). Căn cứ từng thành phần: Event Registry (Leban 2014) — sự kiện phải được vài báo khác nhau đưa (số nguồn
hiệu dụng); Becker (ICWSM 2011) — lượng tin lệch khỏi mức kỳ vọng (van_toc = vận tốc giảm dần chia mức nền theo giờ).

**Ngưỡng CHƯA chỉnh**: chọn trên ngày chọn 05/12/2026 (nhãn mức đáng đưa tin của Claude), đo trên ngày đo 06/12 (người
duyệt) bằng `eventrank.evaluation.promotion_eval`. Cấu hình thiếu ngưỡng → `Rule.from_config` báo lỗi, không đoán.
"""
from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass, fields
from datetime import datetime

from eventrank.trending.score import EventIndex, score_at


@dataclass(frozen=True)
class Rule:
    min_sources_eff: float
    burst_min: float
    score_up: float
    score_down: float
    quiet_hours: float

    def __post_init__(self):
        if not self.score_down < self.score_up:
            raise ValueError("cần score_down < score_up (trễ hai ngưỡng)")
        if self.quiet_hours <= 0 or self.min_sources_eff < 1 or self.burst_min < 0:
            raise ValueError("quiet_hours > 0, min_sources_eff ≥ 1, burst_min ≥ 0")

    @classmethod
    def from_config(cls, cfg: dict) -> Rule:
        missing = [f.name for f in fields(cls) if cfg.get(f.name) is None]
        if missing:
            raise ValueError(f"ngưỡng nâng hạng chưa chỉnh: {', '.join(missing)} (chỉnh trên ngày chọn 05/12)")
        return cls(**{f.name: float(cfg[f.name]) for f in fields(cls)})


def decide(promoted: bool, row: dict | None, hours_since_last: float, rule: Rule) -> bool:
    """Trạng thái mới tại t. `row`: dòng của score_at (None = không là ứng viên tại t)."""
    if not promoted:
        return row is not None and (
            (row["n_nguon_hd"] >= rule.min_sources_eff and row["van_toc"] >= rule.burst_min) or row["score"] >= rule.score_up)
    score = row["score"] if row is not None else 0.0
    return not (score < rule.score_down and hours_since_last >= rule.quiet_hours)


def series(idx: EventIndex, times: list[datetime], cfg: dict, b: list[float], rule: Rule,
           promoted: set[str] | None = None) -> list[dict]:
    """Chạy luật qua các mốc `times` (tăng dần). Mỗi mốc trả một dòng cho mỗi sự kiện là ứng viên hoặc đang được nâng:
    t, event_id, promoted, event ('promote' | 'demote' | ''), rank (thứ hạng trong số sự kiện đã nâng, theo score;
    None nếu chưa nâng), score, n_nguon_hd, van_toc, so_bai_den_t. `promoted`: trạng thái đầu (khi chạy tiếp)."""
    state = set(promoted or ())
    out: list[dict] = []
    for t in times:
        tt = t.timestamp()
        rows = {r["event_id"]: r for r in score_at(idx, t, cfg, b)}
        step = []
        for eid in sorted(set(rows) | state):
            ts = idx.ev[eid]["ts"]
            k = bisect_right(ts, tt)
            since = (tt - ts[k - 1]) / 3600 if k else math.inf
            row = rows.get(eid)
            was = eid in state
            now = decide(was, row, since, rule)
            (state.add if now else state.discard)(eid)
            step.append({"t": t, "event_id": eid, "promoted": now,
                         "event": "promote" if now and not was else "demote" if was and not now else "",
                         "rank": None, "score": row["score"] if row else 0.0,
                         "n_nguon_hd": row["n_nguon_hd"] if row else None, "van_toc": row["van_toc"] if row else 0.0,
                         "so_bai_den_t": k})
        for rank, r in enumerate(sorted((r for r in step if r["promoted"]), key=lambda r: (-r["score"], r["event_id"])), 1):
            r["rank"] = rank
        out += step
    return out
