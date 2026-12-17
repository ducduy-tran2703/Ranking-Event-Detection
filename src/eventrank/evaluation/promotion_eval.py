"""Đánh giá luật nâng hạng (src/eventrank/trending/promote.py) kiểu "event surfacing" của Becker và cs. (ICWSM 2011).

Mỗi giờ t, một hệ thống trả danh sách sự kiện xếp hạng; chấm top-k theo nhãn MỨC ĐÁNG ĐƯA TIN của cụm vàng
(0 = không phải sự kiện/tin định kỳ, 1 = sự kiện thường, 2 = sự kiện quan trọng; bộ tháng 12, xem
docs/nghien-cuu-danh-gia-gom-cum.md). Quy ước:
- Sự kiện dự đoán → cụm vàng theo ĐA SỐ bài đã gán nhãn của nó (hoà → id nhỏ hơn); không bài nào có nhãn → chưa chấm,
  bị BỎ khỏi danh sách trước khi cắt top-k (danh sách rút gọn, "condensed list" — Sakai 2007).
- Cụm vàng xuất hiện lần thứ hai trong cùng một top-k (gom cụm tách đôi sự kiện) có lợi ích 0: không thưởng trùng lặp.
- Cụm 1 bài không có nhãn mức (chỉ cụm ≥ 2 bài được chấm) → lợi ích 0.
- P@k: tỉ lệ ô top-k có mức ≥ 1; P2@k: mức = 2; báo động giả: tỉ lệ ô có lợi ích 0.
- NDCG@k, lợi ích 2^mức − 1; DCG lý tưởng lấy từ `pool[t]` = các cụm vàng đang "sống" tại t (do bên gọi định nghĩa,
  giống nhau cho mọi hệ thống nên so sánh công bằng).
- Độ trễ: với mỗi cụm vàng mức ≥ `level`, số giờ từ bài đầu tiên của cụm tới giờ đầu tiên nó lọt top-k.
- So sánh hai hệ thống: chênh lệch trung bình theo giờ, CI 95% bằng bootstrap KHỐI vòng tròn trên các giờ (các giờ liền
  nhau tương quan nên không rút từng giờ độc lập).
Baseline bắt buộc (`baselines`): ≥ 2 bài (luật hiện tại), ≥ 5 bài (Event Registry), ≥ 2 báo, tăng nhanh nhất
(Becker/Petrović: nhiều bài nhất trong cửa sổ 3 h), top-k theo t2 không hai ngưỡng.
Theo luồng (`streaming_rankings`): thành viên sự kiện tại giờ t lấy từ ẢNH CHỤP phân cụm của lần phát lại tại t (không
dùng phân cụm cuối luồng — tránh rò rỉ tương lai qua thành viên cụm, hạn chế (a) của trending/score.py).
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Mapping
from datetime import datetime

import numpy as np

from eventrank.trending.promote import Rule, series
from eventrank.trending.score import EventIndex, score_at


def gold_map(events: Mapping[str, list[str]], article_gold: Mapping[str, str]) -> dict[str, str | None]:
    out: dict[str, str | None] = {}
    for eid, arts in events.items():
        c = Counter(article_gold[a] for a in arts if a in article_gold)
        out[eid] = min(c, key=lambda g: (-c[g], g)) if c else None
    return out


def _top(ranking: list[str], ev2gold: Mapping[str, str | None], k: int) -> list[str]:
    return [g for g in (ev2gold.get(e) for e in ranking) if g is not None][:k]


def surfacing(rankings: Mapping[datetime, list[str]], ev2gold: Mapping[str, str | None], gain: Mapping[str, int],
              pool: Mapping[datetime, set[str]], k: int = 10) -> list[dict]:
    rows = []
    for t in sorted(rankings):
        top = _top(rankings[t], ev2gold, k)
        seen: set[str] = set()
        gains = []
        for g in top:
            gains.append(0 if g in seen else int(gain.get(g, 0)))
            seen.add(g)
        ideal = sorted((int(gain.get(g, 0)) for g in pool.get(t, ())), reverse=True)[:k]
        idcg = sum((2**v - 1) / math.log2(i + 2) for i, v in enumerate(ideal))
        dcg = sum((2**v - 1) / math.log2(i + 2) for i, v in enumerate(gains))
        n = len(gains)
        rows.append({"t": t, "n": n,
                     "p_at_k": sum(v >= 1 for v in gains) / n if n else None,
                     "p2_at_k": sum(v >= 2 for v in gains) / n if n else None,
                     "false_alarm": sum(v == 0 for v in gains) / n if n else None,
                     "ndcg_at_k": dcg / idcg if idcg else None})
    return rows


def latency(rankings: Mapping[datetime, list[str]], ev2gold: Mapping[str, str | None], gain: Mapping[str, int],
            first: Mapping[str, datetime], k: int = 10, level: int = 2) -> dict:
    targets = {g for g, v in gain.items() if v >= level}
    hours: dict[str, float] = {}
    for t in sorted(rankings):
        for g in set(_top(rankings[t], ev2gold, k)) & (targets - set(hours)):
            hours[g] = max(0.0, (t - first[g]).total_seconds() / 3600)
    return {"n": len(targets), "n_surfaced": len(hours), "hours": hours,
            "median": float(np.median(list(hours.values()))) if hours else None}


def paired_block_bootstrap(a, b, block: int = 3, n: int = 2000, seed: int = 0) -> tuple[float, float, float]:
    """(trung bình a − b, CI 2,5%, CI 97,5%) trên các giờ có cả hai giá trị; khối vòng tròn dài `block` giờ."""
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    d = (a - b)[~(np.isnan(a) | np.isnan(b))]
    if not len(d):
        raise ValueError("không có giờ nào chung để so")
    rng = np.random.default_rng(seed)
    m = math.ceil(len(d) / block)
    starts = rng.integers(0, len(d), size=(n, m))
    idx = (starts[:, :, None] + np.arange(block)).reshape(n, -1)[:, :len(d)] % len(d)
    boot = d[idx].mean(axis=1)
    return float(d.mean()), float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5))


def baselines(idx: EventIndex, times: list[datetime], cfg: dict, b: list[float]) -> dict[str, dict[datetime, list[str]]]:
    out: dict[str, dict[datetime, list[str]]] = {n: {} for n in ("min2_bai", "min5_bai", "min2_bao", "tang_nhanh_nhat", "t2_topk")}
    for t in times:
        rows = score_at(idx, t, {**cfg, "min_so_bai": 1}, b)              # đã sắp theo điểm t2 giảm dần
        out["t2_topk"][t] = [r["event_id"] for r in rows]
        out["min2_bai"][t] = [r["event_id"] for r in rows if r["so_bai_den_t"] >= 2]
        out["min5_bai"][t] = [r["event_id"] for r in rows if r["so_bai_den_t"] >= 5]
        out["min2_bao"][t] = [r["event_id"] for r in rows if r["so_bao"] >= 2]
        out["tang_nhanh_nhat"][t] = [r["event_id"] for r in sorted(rows, key=lambda r: (-r["so_bai_3h"], -r["score"], r["event_id"]))]
    return out


def streaming_rankings(snapshots: list[tuple[datetime, Mapping[str, str]]], meta: Mapping[str, Mapping], cfg: dict,
                       b: list[float], rule: Rule, article_gold: Mapping[str, str]
                       ) -> tuple[dict[str, dict[datetime, list[str]]], dict[str, str | None]]:
    """Xếp hạng mỗi giờ của luật nâng hạng ("luat_nang_hang": sự kiện đã nâng theo thứ hạng) và của các baseline.

    `snapshots`: [(t, bài → sự kiện)] tăng dần theo t, phân cụm của lần phát lại tại t; `meta`: bài → {ts, source, title}.
    Sự kiện đã nâng mà biến mất ở ảnh chụp sau (bị gộp/tách) → sự kiện chứa đa số bài cũ của nó KẾ THỪA trạng thái nâng.
    Khoá xếp hạng = "event_id@t" vì thành viên (và cụm vàng đa số) của một event_id đổi theo giờ; `ev2gold` theo khoá."""
    names = ("luat_nang_hang", "min2_bai", "min5_bai", "min2_bao", "tang_nhanh_nhat", "t2_topk")
    ranks: dict[str, dict[datetime, list[str]]] = {n: {} for n in names}
    ev2gold: dict[str, str | None] = {}
    state: set[str] = set()
    prev: dict[str, list[str]] = {}
    for t, assign in snapshots:
        tt = t.timestamp()
        members: dict[str, list[str]] = defaultdict(list)
        for a, e in assign.items():
            if meta[a]["ts"] <= tt:
                members[e].append(a)
        idx = EventIndex([{"event_id": e, "ts": meta[a]["ts"], "source": meta[a]["source"], "title": meta[a]["title"]}
                          for e, arts in members.items() for a in arts])
        carried = set()
        for e in state:
            if e in members:
                carried.add(e)
                continue
            c = Counter(assign[a] for a in prev.get(e, ()) if a in assign and assign[a] in members)
            if c:
                carried.add(min(c, key=lambda x: (-c[x], x)))
        rows = series(idx, [t], cfg, b, rule, promoted=carried)
        state = {r["event_id"] for r in rows if r["promoted"]}
        key = f"@{t.isoformat()}"
        ranks["luat_nang_hang"][t] = [r["event_id"] + key for r in sorted((r for r in rows if r["promoted"]),
                                                                            key=lambda r: r["rank"])]
        for n, by_t in baselines(idx, [t], cfg, b).items():
            ranks[n][t] = [e + key for e in by_t[t]]
        ev2gold.update({e + key: g for e, g in gold_map(members, article_gold).items()})
        prev = dict(members)
    return ranks, ev2gold
