"""Chấm phần B (giai đoạn 4): gom cụm theo luồng trên bộ GÁN NHÃN THEO CỤM + số đo vận hành.

Đầu vào là lịch sử phát lại của experiments/news_event_streaming (bảng article_history: một dòng mỗi khi trạng thái của
bài đổi; cycles: giờ và thời gian chạy từng chu kỳ). Số đo (lý do chọn: docs/nghien-cuu-danh-gia-gom-cum.md mục 1):
- **B-Cubed P/R/F1** trên phân cụm CUỐI luồng, chỉ trên bài được chấm (`ids`, bên gọi bỏ bài loại "x"). Bài chưa gán =
  cụm 1 bài. CI 95%: bootstrap lấy lại CỤM VÀNG bằng trọng số (`cluster_eval.boot_weights`); hai hệ thống so ghép cặp
  trên CÙNG trọng số (cùng `seed`, cùng `ids`).
- **Đổi sự kiện** (độ ổn định event_id): số lần một bài đã gán bị chuyển sang cụm khác (lần gán đầu không tính).
- **Độ trễ phát hiện**: với cụm vàng có ≥ 2 báo, từ giờ đăng bài đầu tiên của BÁO THỨ HAI tới chu kỳ đầu tiên có hai bài
  khác báo của cụm đó nằm chung một cụm dự đoán (theo TDT: phát hiện = gom được tin từ nhiều nguồn).
- **Thời gian chạy** mỗi chu kỳ phát lại (bỏ chu kỳ INIT).
- **AMI, ARI** (phụ, không CI — xem `ami_ari`): để so được với các bài báo cùng hướng; quyết định dựa trên B-Cubed.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import datetime
from itertools import pairwise

import numpy as np

from eventrank.evaluation.cluster_eval import boot_weights, f1, per_item

Timeline = dict[str, list[tuple[int, str | None]]]


def timelines(rows: Iterable[tuple[str, int, str | None, str]]) -> Timeline:
    """(article_id, cycle, cluster_id, status) → bài → [(chu kỳ, cụm hoặc None)] theo thứ tự chu kỳ."""
    out: dict[str, list[tuple[int, str | None]]] = defaultdict(list)
    for aid, cycle, cid, _status in rows:
        out[aid].append((int(cycle), cid or None))
    return {a: sorted(v, key=lambda x: x[0]) for a, v in out.items()}


def final_assignment(tl: Timeline) -> dict[str, str]:
    return {a: (v[-1][1] or f"s-{a}") for a, v in tl.items()}


def assignment_at(tl: Timeline, cycle: int) -> dict[str, str]:
    """Phân cụm SAU chu kỳ `cycle`: bài → cụm, chỉ bài đã được gán (bài chưa đến hoặc đang chờ thì vắng mặt)."""
    out = {}
    for a, v in tl.items():
        last = None
        for c, cid in v:
            if c > cycle:
                break
            last = cid
        if last:
            out[a] = last
    return out


def churn(tl: Timeline) -> dict:
    moves, moved = 0, 0
    for v in tl.values():
        seen = [c for _, c in v if c]
        n = sum(1 for x, y in pairwise(seen) if x != y)
        moves += n
        moved += n > 0
    return {"n_moves": moves, "articles_moved": moved, "n_articles": len(tl)}


def score(pred: Mapping[str, str], gold: Mapping[str, str], ids: list[str], n_boot: int = 2000, seed: int = 0) -> dict:
    p = np.array([pred.get(a, f"s-{a}") for a in ids], dtype=object)
    g = np.array([gold[a] for a in ids], dtype=object)
    idx = np.arange(len(ids))
    P, R = per_item(p, g, idx)
    W = boot_weights(g, idx, n_boot, seed)
    boot = np.array([f1(P, R, w) for w in W])
    return {"precision": float(P.mean()), "recall": float(R.mean()), "f1": f1(P, R), "n": len(ids),
            "ci": (float(np.percentile(boot, 2.5)), float(np.percentile(boot, 97.5))), "_boot": boot, "_weights": W}


def ami_ari(pred: Mapping[str, str], gold: Mapping[str, str], ids: list[str]) -> dict:
    """AMI, ARI — số đo PHỤ để so với USTORY/SCStory, KHÔNG có CI và không dùng để quyết định.

    Vì sao không có CI: bootstrap lấy lại cụm vàng làm hai số này lệch LÊN, vì khi một lượt rút thiếu một trong hai cụm vàng
    bị gộp nhầm thì lỗi gộp biến mất (AMI/ARI không tách theo từng bài như B-Cubed). Đo trên VIMS 08/12/2026, 200 lượt
    (P1 L84, ARI 0,794): có hoàn lại giữ nhãn → trung vị 0,879, CI [0,813; 0,923] không chứa ước lượng; gắn nhãn bản sao
    riêng → [0,819; 0,912]; lấy nửa số cụm không hoàn lại → trung vị 0,870."""
    from sklearn.metrics import adjusted_mutual_info_score, adjusted_rand_score

    p = [pred.get(a, f"s-{a}") for a in ids]
    g = [gold[a] for a in ids]
    return {"ami": float(adjusted_mutual_info_score(g, p)), "ari": float(adjusted_rand_score(g, p))}


def paired(a: dict, b: dict) -> tuple[float, float, float]:
    """(F1 a − F1 b, CI 2,5%, 97,5%); a và b phải chấm trên cùng ids với cùng seed."""
    if not np.array_equal(a["_weights"], b["_weights"]):
        raise ValueError("hai kết quả không cùng trọng số bootstrap (khác ids hoặc seed)")
    d = a["_boot"] - b["_boot"]
    return a["f1"] - b["f1"], float(np.percentile(d, 2.5)), float(np.percentile(d, 97.5))


def detection_latency(tl: Timeline, gold: Mapping[str, str], published: Mapping[str, datetime],
                      source: Mapping[str, str], cycle_at: Mapping[int, datetime]) -> dict:
    members: dict[str, list[str]] = defaultdict(list)
    for a, g in gold.items():
        if a in tl:
            members[g].append(a)
    hours: dict[str, float] = {}
    targets = 0
    for g, arts in members.items():
        arts.sort(key=lambda a: published[a])
        first_src = source[arts[0]]
        second = next((a for a in arts if source[a] != first_src), None)
        if second is None:
            continue
        targets += 1
        events = sorted((c, a, cid) for a in arts for c, cid in tl[a])
        where: dict[str, str | None] = {}
        for k, (c, a, cid) in enumerate(events):
            where[a] = cid
            if k + 1 < len(events) and events[k + 1][0] == c:
                continue                                       # xét sau khi áp hết thay đổi của chu kỳ c
            srcs: dict[str, set[str]] = defaultdict(set)
            for b, x in where.items():
                if x:
                    srcs[x].add(source[b])
            if any(len(s) >= 2 for s in srcs.values()):
                hours[g] = max(0.0, (cycle_at[c] - published[second]).total_seconds() / 3600)
                break
    vals = list(hours.values())
    return {"n": targets, "n_detected": len(hours), "hours": hours,
            "median": float(np.median(vals)) if vals else None, "p90": float(np.percentile(vals, 90)) if vals else None}


def runtime(cycles: Iterable[Mapping]) -> dict:
    xs = [float(c["elapsed_seconds"]) for c in cycles if str(c["kind"]).upper() != "INIT"]
    return {"n_cycles": len(xs), "total_s": float(sum(xs)), "median_s": float(np.median(xs)) if xs else None,
            "p95_s": float(np.percentile(xs, 95)) if xs else None}
