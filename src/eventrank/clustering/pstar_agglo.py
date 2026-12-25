"""P★-agglo: gom lại định kỳ. Mỗi lần có bài mới, gom lại mọi bài trong cửa sổ bằng average-linkage trên điểm

    s(i, j) = cos_emb(i, j) + β·cos_tfidf(i, j) + γ·G(t_i − t_j),  G(Δ) = exp(−Δ²/2σ²)

- Gộp dần từ hai cụm giống nhau nhất, dừng khi không còn hai cụm nào có điểm TRUNG BÌNH giữa các bài đạt `tau`.
- Hai bài đăng cách nhau quá `window_days` ngày, hoặc khác `group`, coi như xa nhất (điểm −s_max, s_max = 1 + β + γ).
- `group` (số nguyên cho từng bài) dùng cho bản tin giá hằng ngày và cho hai phía một lần hệ thống nghỉ lâu. Vì cặp khác nhóm luôn
  xa nhất nên gom riêng từng nhóm cho cùng kết quả.
- Chỉ dựng cây trong từng thành phần liên thông của đồ thị s ≥ tau. Trung bình ≥ tau thì phải có ít nhất một cặp ≥ tau, nên hai thành
  phần khác nhau không bao giờ gộp, và kết quả giống hệt một cây trên cả cửa sổ (test `test_khop_ban_tham_chieu…`). Trên 5.734 bài của
  thang12_0309, thành phần lớn nhất khoảng 700 bài.

Hàm thuần trên mảng. Khớp cụm mới với sự kiện cũ (`reconcile`) và đọc/ghi DB nằm ở serving/worker.py. Tham số chọn trên ktlab và
thang12_0309: docs/ket-qua-thu-nghiem/chon_mo_hinh_e5_hay_mast.md.
"""
from __future__ import annotations

from dataclasses import dataclass, fields

import numpy as np
import scipy.sparse as sp

HOUR, DAY = 3600.0, 86400.0


@dataclass(frozen=True)
class AggloConfig:
    beta: float
    gamma: float
    sigma_hours: float
    window_days: float
    tau: float

    @classmethod
    def from_config(cls, cfg: dict) -> AggloConfig:
        missing = [f.name for f in fields(cls) if cfg.get(f.name) is None]
        if missing:
            raise ValueError(f"cấu hình P★-agglo thiếu khoá: {', '.join(missing)}")
        c = cls(**{f.name: float(cfg[f.name]) for f in fields(cls)})
        if c.sigma_hours <= 0 or c.window_days <= 0 or c.beta < 0 or c.gamma < 0:
            raise ValueError("cấu hình P★-agglo: sigma_hours, window_days phải > 0; beta, gamma phải ≥ 0")
        return c

    @property
    def smax(self) -> float:
        return 1.0 + self.beta + self.gamma


def _scores(E: np.ndarray, T: sp.csr_matrix | None, t: np.ndarray, cfg: AggloConfig, a: int, b: int, hi: int) -> np.ndarray:
    """Điểm giữa các bài [a, b) và các bài [a, hi)."""
    S = E[a:b] @ E[a:hi].T
    if cfg.beta:
        S += cfg.beta * (T[a:b] @ T[a:hi].T).toarray()
    dt = np.abs(t[a:b, None] - t[None, a:hi])
    if cfg.gamma:
        S += cfg.gamma * np.exp(-((dt / HOUR) ** 2) / (2 * cfg.sigma_hours ** 2))
    S[dt > cfg.window_days * DAY] = -cfg.smax
    return S


def _components(E: np.ndarray, T: sp.csr_matrix | None, t: np.ndarray, cfg: AggloConfig, block: int) -> np.ndarray:
    from scipy.sparse.csgraph import connected_components

    n, ii, jj = len(t), [], []
    for a in range(0, n, block):
        b = min(a + block, n)
        hi = int(np.searchsorted(t, t[b - 1] + cfg.window_days * DAY, side="right"))
        i, j = np.nonzero(_scores(E, T, t, cfg, a, b, hi) >= cfg.tau)
        up = j > i
        ii.append(a + i[up])
        jj.append(a + j[up])
    i, j = np.concatenate(ii), np.concatenate(jj)
    return connected_components(sp.csr_matrix((np.ones(len(i), bool), (i, j)), shape=(n, n)), directed=False)[1]


def _cut(E: np.ndarray, T: sp.csr_matrix | None, t: np.ndarray, cfg: AggloConfig, block: int) -> np.ndarray:
    """Nhãn 0..k−1 của average-linkage trên các bài đã cho (khoảng cách = s_max − điểm), cắt ở tau."""
    from scipy.cluster.hierarchy import fcluster, linkage

    n, k = len(t), 0
    D = np.empty(n * (n - 1) // 2)                                            # tam giác trên, đúng dạng scipy cần
    for a in range(0, n, block):
        b = min(a + block, n)
        S = _scores(E, T, t, cfg, a, b, n)
        for r in range(b - a):
            row = S[r, r + 1:]
            D[k:k + len(row)] = cfg.smax - row
            k += len(row)
    return fcluster(linkage(np.maximum(D, 0, out=D), "average"), cfg.smax - cfg.tau, "distance") - 1


def cluster(E: np.ndarray, T: sp.csr_matrix | None, times: np.ndarray, cfg: AggloConfig, group: np.ndarray | None = None,
            block: int = 1024) -> tuple[np.ndarray, dict]:
    """(nhãn cụm 0..k−1, thống kê). Hàng của E và T phải chuẩn hoá L2 (hàng 0 được phép); β = 0 thì T được để None."""
    E, times = np.asarray(E, dtype=np.float32), np.asarray(times, dtype=np.float64)
    T = sp.csr_matrix(T, dtype=np.float32) if cfg.beta else None
    group = np.zeros(len(times), dtype=np.int64) if group is None else np.asarray(group)
    order = np.lexsort((times, group))
    lab, nxt, largest = np.full(len(times), -1, dtype=np.int64), 0, 0
    for idx in np.split(order, np.nonzero(np.diff(group[order]))[0] + 1):
        Eg, Tg, tg = E[idx], T[idx] if T is not None else None, times[idx]
        comp = _components(Eg, Tg, tg, cfg, block)
        size = np.bincount(comp)
        largest = max(largest, int(size.max()))
        for c in np.nonzero(size)[0]:
            m = np.nonzero(comp == c)[0]
            sub = _cut(Eg[m], Tg[m] if Tg is not None else None, tg[m], cfg, block) if len(m) > 2 else np.zeros(len(m), dtype=np.int64)
            lab[idx[m]] = nxt + sub
            nxt += int(sub.max()) + 1
    return lab, {"n_clusters": nxt, "largest_component": largest}
