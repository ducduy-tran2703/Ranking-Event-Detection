"""Đánh dấu bài gần trùng giữa các báo (`articles.dup_group_id`). Chỉ đánh dấu, không bỏ bài nào.

Hai bài KHÁC báo, đăng cách nhau ≤ 1 ngày, là gần trùng khi Jaccard trên các cụm 5 âm tiết liên tiếp của sapo + thân bài ≥ 0,6.
Nhóm = thành phần liên thông; mã nhóm = article_id của bài đăng sớm nhất lúc nhóm hình thành, sau đó không đổi.

Ngưỡng 0,6 chọn trên thang12_0309 (5.734 bài; experiments/clustering_selection/near_dup.py): phân bố Jaccard có hai đỉnh, đáy
nằm ở 0,6–0,7. 213 cặp ≥ 0,6, 98,6 % cùng sự kiện theo nhãn đã duyệt; 159 cặp trong số đó khác tiêu đề, so tiêu đề sẽ bỏ sót.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from typing import NamedTuple

import numpy as np
import scipy.sparse as sp

SHINGLE, THRESHOLD, WINDOW_SECONDS, MIN_SHINGLES = 5, 0.6, 86400.0, 20
_PUNCT = re.compile(r"[^\w\s]")


class Item(NamedTuple):
    article_id: str
    ts: float
    source: str
    shingles: frozenset[int]
    group: str | None = None                 # dup_group_id đã có


def shingles(sapo: str | None, content: str | None, k: int = SHINGLE) -> frozenset[int]:
    w = _PUNCT.sub(" ", unicodedata.normalize("NFC", f"{sapo or ''} {content or ''}").lower()).split()
    return frozenset(hash(tuple(w[i:i + k])) for i in range(len(w) - k + 1))


def _pairs(items: Sequence[Item], new: np.ndarray, threshold: float, window: float) -> list[tuple[int, int]]:
    size = np.array([len(x.shingles) for x in items])
    vocab: dict[int, int] = {}
    cols = np.array([vocab.setdefault(s, len(vocab)) for x in items for s in x.shingles], dtype=np.int64)
    M = sp.csr_matrix((np.ones(len(cols), np.float32), cols, np.concatenate([[0], np.cumsum(size)])),
                      shape=(len(items), max(len(vocab), 1)))
    keep = np.asarray(M.sum(0)).ravel() >= 2                       # cụm từ chỉ có ở một bài không tạo cặp nào
    M = M[:, keep]
    inter = (M[new] @ M.T).tocoo()
    i, j = new[inter.row], inter.col
    ts, src = np.array([x.ts for x in items]), np.array([x.source for x in items])
    ok = ((inter.data / (size[i] + size[j] - inter.data) >= threshold) & (src[i] != src[j])
          & (np.abs(ts[i] - ts[j]) <= window) & (np.minimum(size[i], size[j]) >= MIN_SHINGLES))
    return list(zip(i[ok].tolist(), j[ok].tolist(), strict=True))


def group(items: Sequence[Item], threshold: float = THRESHOLD, window: float = WINDOW_SECONDS) -> dict[str, str]:
    """article_id → mã nhóm cho các bài CẦN GHI (bài chưa có nhóm mà gần trùng với bài khác). Nhóm đã có giữ nguyên mã."""
    new = np.array([k for k, x in enumerate(items) if x.group is None and len(x.shingles) >= MIN_SHINGLES], dtype=np.int64)
    if not len(new) or len(items) < 2:
        return {}
    parent = list(range(len(items)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i, j in _pairs(items, new, threshold, window):
        a, b = find(i), find(j)
        if a != b:
            parent[max(a, b)] = min(a, b)
    comps: dict[int, list[int]] = {}
    for k in range(len(items)):
        comps.setdefault(find(k), []).append(k)
    out = {}
    for ks in comps.values():
        if len(ks) < 2:
            continue
        ks.sort(key=lambda k: (items[k].ts, items[k].article_id))
        gid = next((items[k].group for k in ks if items[k].group), items[ks[0]].article_id)
        out |= {items[k].article_id: gid for k in ks if items[k].group is None}
    return out
