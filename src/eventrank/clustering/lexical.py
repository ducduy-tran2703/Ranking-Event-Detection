"""TF-IDF cho gom cụm (P★-agglo, P★-sp): tách từ, đếm từ, và trọng số với IDF trượt theo thời gian.

- Văn bản: tiêu đề + sapo + thân bài. NFC → tách từ pyvi (trên chữ gốc) → chữ thường → bỏ dấu câu → bỏ từ dừng.
- IDF của một bài đăng lúc t đếm trên các bài đăng trong [t − `days`, t], gồm chính nó: idf(w) = ln((1 + n) / (1 + df(w))) + 1.
  Từ có trong hơn `max_df` số bài của cửa sổ bị trọng số 0. Vectơ = tf thô × idf, chuẩn hoá L2.
- Vectơ của một bài tính MỘT lần lúc bài được gom lần đầu rồi lưu lại (bảng article_terms), nên điểm giữa hai bài không đổi khi IDF trôi.

Từ dừng: stopwords/vietnamese-stopwords (MIT, © 2015 Van-Duyet Le), xem resources/LICENSE-vietnamese-stopwords.txt.
Cách tính giống hệt thí nghiệm chọn cấu hình (experiments/clustering_selection); đổi cách tách từ hay danh sách từ dừng thì
phải tăng `lexical_version` trong cấu hình, nếu không vectơ cũ và mới lẫn nhau.
"""
from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from functools import lru_cache
from pathlib import Path

import numpy as np
import scipy.sparse as sp

STOP = Path(__file__).with_name("resources") / "vietnamese-stopwords-dash.txt"
_WORD = re.compile(r"\w", re.UNICODE)
DAY = 86400.0

Doc = tuple[Sequence[str], Sequence[float]]              # (từ, số lần) hoặc (từ, trọng số)


@lru_cache(maxsize=1)
def stopwords() -> frozenset[str]:
    lines = STOP.read_text(encoding="utf-8").splitlines()
    return frozenset(unicodedata.normalize("NFC", x).strip().lower() for x in lines if x.strip() and not x.startswith("#"))


def _pyvi(text: str) -> str:
    from pyvi import ViTokenizer

    return ViTokenizer.tokenize(text)


def doc_text(title: str | None, sapo: str | None, content: str | None) -> str:
    return " . ".join(p for p in (title, sapo, content) if p)


def tokenize(text: str, splitter: Callable[[str], str] | None = None) -> list[str]:
    stop = stopwords()
    words = (w.lower() for w in (splitter or _pyvi)(unicodedata.normalize("NFC", text)).split())
    return [w for w in words if _WORD.search(w) and w not in stop]


def term_counts(tokens: Iterable[str]) -> tuple[list[str], list[int]]:
    c = Counter(tokens)
    terms = sorted(c)
    return terms, [c[t] for t in terms]


def rolling_weights(docs: Sequence[Doc], times: np.ndarray, days: float, max_df: float = 0.85,
                    rows: Iterable[int] | None = None) -> list[list[float] | None]:
    """Trọng số (song song với danh sách từ) của các dòng `rows` (mặc định mọi dòng). `docs` phải xếp theo `times` tăng dần."""
    times = np.asarray(times, dtype=np.float64)
    if (np.diff(times) < 0).any():
        raise ValueError("rolling_weights: bài phải xếp theo giờ đăng tăng dần")
    want = set(range(len(docs)) if rows is None else rows)
    out: list[list[float] | None] = [None] * len(docs)
    df: Counter = Counter()
    lo = hi = 0
    for i in range(len(docs)):
        while hi < len(docs) and times[hi] <= times[i]:
            df.update(docs[hi][0])
            hi += 1
        while times[lo] < times[i] - days * DAY:
            df.subtract(docs[lo][0])
            lo += 1
        if i not in want:
            continue
        n = hi - lo
        w = [0.0 if df[t] > max_df * n else tf * (math.log((1 + n) / (1 + df[t])) + 1) for t, tf in zip(*docs[i], strict=True)]
        norm = math.sqrt(sum(x * x for x in w))
        out[i] = [x / norm for x in w] if norm else w
    return out


def matrix(docs: Sequence[Doc]) -> sp.csr_matrix:
    """(từ, trọng số) của từng bài → ma trận thưa bài × từ."""
    vocab: dict[str, int] = {}
    idx = [vocab.setdefault(t, len(vocab)) for terms, _ in docs for t in terms]
    data = np.array([w for _, ws in docs for w in ws], dtype=np.float32)
    ptr = np.cumsum([0] + [len(terms) for terms, _ in docs])
    return sp.csr_matrix((data, np.array(idx, dtype=np.int64), ptr), shape=(len(docs), max(len(vocab), 1)))
