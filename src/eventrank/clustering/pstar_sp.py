"""P★-sp: gom cụm tuần tự. Mỗi bài, theo giờ đăng, vào cụm đang mở có điểm cao nhất nếu đạt ngưỡng, không thì mở cụm mới.

    s(d, c) = cos_emb(d, tâm c) + β·cos_tfidf(d, tâm c) + γ·½[G(t_d − t_mới(c)) + G(t_d − t_cũ(c))],  G(Δ) = exp(−Δ²/2σ²)

- Tâm cụm = tổng vectơ (đã chuẩn hoá L2) của các bài trong cụm, tính riêng cho embedding và cho TF-IDF.
- Bài đã gán không bao giờ đổi cụm, cụm không gộp với nhau.
- Cụm mở với bài đăng lúc t khi t − t_mới ≤ E và t_cũ − t ≤ E. Chỉ xét GIỜ ĐĂNG, không xét giờ cào: bài đến muộn được đối
  chiếu với các cụm còn mở vào lúc nó đăng.
- `cuts` (giờ đăng bài đầu tiên sau mỗi lần hệ thống nghỉ lâu, tăng dần): bài và cụm ở hai phía một lần nghỉ không vào chung,
  dù cụm chưa quá E. Bài sau khi bật lại chỉ gom với nhau.
- `kind` (số nguyên cho từng bài), `seed_kind` (cho từng cụm có sẵn): bài chỉ vào cụm cùng loại; cụm mới mang loại của bài mở nó.
  Dùng cho bản tin giá hằng ngày (clustering/price_series.py).
- Hoà điểm → cụm có mã nhỏ hơn (người gọi đánh mã theo thứ tự mở cụm).

Hàm thuần trên mảng; đọc/ghi DB nằm ở serving/worker.py. Chọn tham số: docs/ket-qua-thu-nghiem/chon_cau_hinh_gom_cum_0309.md.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, fields

import numpy as np
import scipy.sparse as sp

HOUR, DAY = 3600.0, 86400.0


@dataclass(frozen=True)
class SpConfig:
    beta: float
    gamma: float
    sigma_hours: float
    expire_days: float
    tau: float

    @classmethod
    def from_config(cls, cfg: dict) -> SpConfig:
        missing = [f.name for f in fields(cls) if cfg.get(f.name) is None]
        if missing:
            raise ValueError(f"cấu hình P★-sp thiếu khoá: {', '.join(missing)}")
        c = cls(**{f.name: float(cfg[f.name]) for f in fields(cls)})
        if c.sigma_hours <= 0 or c.expire_days <= 0 or c.beta < 0 or c.gamma < 0:
            raise ValueError("cấu hình P★-sp: sigma_hours, expire_days phải > 0; beta, gamma phải ≥ 0")
        return c


def _kernel(dt: np.ndarray, sigma_hours: float) -> np.ndarray:
    return np.exp(-((dt / HOUR) ** 2) / (2 * sigma_hours ** 2))


def gaps(times: np.ndarray, min_hours: float) -> list[tuple[float, float]]:
    """Các khoảng (giờ đăng bài cuối trước, giờ đăng bài đầu sau) dài hơn `min_hours` không có bài nào của bất kỳ báo nào: hệ
    thống đã nghỉ lâu hơn khoảng cào bù. Lúc chạy bình thường khoảng hở dài nhất đo được là 4 giờ (28/11–09/12/2026)."""
    t = np.sort(np.asarray(times, dtype=np.float64))
    k = np.nonzero(np.diff(t) > min_hours * HOUR)[0]
    return [(float(t[i]), float(t[i + 1])) for i in k]


def assign(E: np.ndarray, T: sp.csr_matrix, times: np.ndarray, seed: np.ndarray, cfg: SpConfig,
           cuts: np.ndarray | None = None, kind: np.ndarray | None = None, seed_kind: np.ndarray | None = None, chunk: int = 256,
           on_progress: Callable[[int, int], None] | None = None) -> np.ndarray:
    """Nhãn cụm của mọi dòng. `seed[i]` ≥ 0: bài đã thuộc cụm đó (mã liền 0..k−1, đứng trước); −1: bài mới, xử lý theo đúng
    thứ tự dòng (người gọi xếp theo giờ đăng). Cụm mới nhận mã k, k+1, … Hàng của E và T phải chuẩn hoá L2 (hàng 0 được phép)."""
    n, seed = len(times), np.asarray(seed, dtype=np.int64)
    n0 = int((seed >= 0).sum())
    k = int(seed.max()) + 1 if n0 else 0
    if (seed[:n0] < 0).any() or len(np.unique(seed[:n0])) != k:
        raise ValueError("seed: bài đã có cụm phải đứng trước bài mới và mã cụm phải liền từ 0")
    E, T = np.asarray(E, dtype=np.float32), sp.csr_matrix(T, dtype=np.float32)
    times = np.asarray(times, dtype=np.float64)
    lab = seed.copy()
    cap = k + n - n0
    t_new, t_old = np.full(cap, -np.inf), np.full(cap, np.inf)
    cuts = np.zeros(0) if cuts is None else np.asarray(cuts, dtype=np.float64)
    side = np.searchsorted(cuts, times, side="right")                         # bài nằm sau lần nghỉ thứ mấy
    kind = np.zeros(n, dtype=np.int64) if kind is None else np.asarray(kind, dtype=np.int64)
    kind_of = np.zeros(cap, dtype=np.int64)
    ne, nt = np.zeros(cap), np.zeros(cap)                                     # ‖tổng vectơ‖² của từng cụm
    if n0:
        kind_of[seed[:n0]] = kind[:n0]
        if seed_kind is not None:
            kind_of[:k] = seed_kind
        np.maximum.at(t_new, seed[:n0], times[:n0])
        np.minimum.at(t_old, seed[:n0], times[:n0])
        member = sp.csr_matrix((np.ones(n0, np.float32), (seed[:n0], np.arange(n0))), shape=(k, n0))
        ne[:k] = np.square(np.asarray(member @ E[:n0], dtype=np.float64)).sum(1)
        nt[:k] = np.asarray((member @ T[:n0]).astype(np.float64).power(2).sum(1)).ravel()
    expire = cfg.expire_days * DAY
    for a in range(n0, n, chunk):
        b = min(a + chunk, n)
        Se = E[a:b] @ E[:b].T                                                 # cos giữa bài mới và mọi bài đứng trước nó
        St = (T[a:b] @ T[:b].T).toarray()
        for i in range(a, b):
            de = np.bincount(lab[:i], Se[i - a, :i], minlength=k) if i else np.zeros(0)     # bài · tổng vectơ cụm
            dt = np.bincount(lab[:i], St[i - a, :i], minlength=k) if i else np.zeros(0)
            c = k
            if k:
                gap_new, gap_old = times[i] - t_new[:k], times[i] - t_old[:k]
                is_open = (gap_new <= expire) & (-gap_old <= expire) & (kind_of[:k] == kind[i])
                if len(cuts):
                    is_open &= np.searchsorted(cuts, t_new[:k], side="right") == side[i]
                s = (np.divide(de, np.sqrt(ne[:k]), out=np.zeros(k), where=ne[:k] > 0)
                     + cfg.beta * np.divide(dt, np.sqrt(nt[:k]), out=np.zeros(k), where=nt[:k] > 0))
                if cfg.gamma:
                    s += cfg.gamma * .5 * (_kernel(gap_new, cfg.sigma_hours) + _kernel(gap_old, cfg.sigma_hours))
                s[~is_open] = -np.inf
                best = int(np.argmax(s))
                if s[best] >= cfg.tau:
                    c = best
            if c == k:
                kind_of[c] = kind[i]
                k += 1
                de, dt = np.append(de, 0.0), np.append(dt, 0.0)
            lab[i] = c
            ne[c] += 2 * de[c] + float(Se[i - a, i])
            nt[c] += 2 * dt[c] + float(St[i - a, i])
            t_new[c], t_old[c] = max(t_new[c], times[i]), min(t_old[c], times[i])
        if on_progress is not None:
            on_progress(b - n0, n - n0)
    return lab
