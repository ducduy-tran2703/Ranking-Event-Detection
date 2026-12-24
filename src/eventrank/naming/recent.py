"""Đầu vào đặt tên có trọng số theo độ mới: cùng một sự kiện, tên đổi theo diễn biến.

Trọng số của bài i trong sự kiện: w_i = 2^(−(t_cuối − t_i)/H), t_cuối = giờ đăng của bài mới nhất. ViT5 đã huấn luyện không nhận
trọng số trực tiếp, nên giữ nguyên định dạng đầu vào lúc huấn luyện (text.clean_input) và để trọng số quyết định NỘI DUNG:
- bài dẫn đầu (tít đứng đầu, cũng là tên dự phòng) = argmax w_i · Σ_j w_j·cos(i, j): vừa mới, vừa là trung tâm của các bài mới;
- chỉ đưa vào các bài có w ≥ min_weight, nhiều nhất max_titles tít khác nhau, ít nhất KEEP bài;
- sapo: bài dẫn đầu, rồi bài có trọng số lớn trước, mỗi báo một sapo (dataset.block đọc khoá "w").
Khi nào đặt lại tên: xem worker._needs_name.
"""
from __future__ import annotations

import numpy as np

KEEP = 3


def weights(times: np.ndarray, half_life_hours: float) -> np.ndarray:
    """Giờ đăng (giây) → trọng số trong (0, 1]; bài mới nhất = 1."""
    t = np.asarray(times, dtype=float)
    return 2.0 ** (-(t.max() - t) / 3600 / half_life_hours)


def lead(w: np.ndarray, E: np.ndarray | None) -> int:
    """Chỉ số bài dẫn đầu. E: vectơ đã chuẩn hoá L2, hàng toàn 0 nếu bài chưa có vectơ; None → bài mới nhất."""
    if E is None:
        return int(np.argmax(w))
    return int(np.argmax(np.round(w * (E @ (w @ E)), 6)))


def focus(articles: list[dict], w: np.ndarray, lead: int, max_titles: int, min_weight: float) -> list[dict]:
    """Các bài đưa vào đầu vào, theo thứ tự gốc (thời gian); `medoid` = bài dẫn đầu, `w` = trọng số."""
    picked, seen = {lead}, {articles[lead]["title"].lower()}
    for rank, i in enumerate(sorted(range(len(articles)), key=lambda i: (-w[i], -i))):
        key = articles[i]["title"].lower()
        if len(picked) >= max_titles or (w[i] < min_weight and rank >= KEEP):
            break
        if key not in seen:
            seen.add(key)
            picked.add(i)
    return [{**articles[i], "medoid": i == lead, "w": float(w[i])} for i in sorted(picked)]


def new_share(w: np.ndarray, is_new: np.ndarray) -> float:
    """Phần trọng số của các bài thêm vào từ lần đặt tên trước."""
    return float(w[is_new].sum() / w.sum())
