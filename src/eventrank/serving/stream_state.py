"""Dữ liệu gom cụm mà worker đọc/ghi trong Postgres (dùng bởi serving/worker.py).

- TF-IDF của bài (`article_terms`) và nhóm bài gần trùng (`articles.dup_group_id`): dùng cho cả P★-agglo và P★-sp.
- `load_seeds`: các cụm đang mở, chỉ P★-sp cần. P★-agglo gom lại cả cửa sổ nên không cần trạng thái cụm.

Worker không nhớ gì trong RAM, nên chết giữa chừng thì vòng sau làm tiếp đúng chỗ. Phép tính nằm ở
clustering/{pstar_agglo,pstar_sp,lexical,near_dup}.py.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
import psycopg

from eventrank.clustering import lexical, near_dup

Progress = Callable[[int, int], None]


@dataclass
class Seeds:
    """Bài của các sự kiện còn có thể nhận bài mới, đứng theo sự kiện (mở trước đứng trước)."""
    event_ids: list[str]                 # mã cụm k → event_id
    cluster: np.ndarray                  # mã cụm của từng bài
    article_ids: list[str]
    published: list[datetime]
    E: np.ndarray
    titles: list[str]


def load_seeds(conn: psycopg.Connection, model_version: str, low: datetime, high: datetime, dim: int) -> Seeds:
    """Sự kiện (kể cả đang ẩn hay đã đóng) có khoảng thời gian chạm [low, high]. Bài chưa có vectơ của mô hình đang dùng thì bỏ
    qua; sự kiện không có bài nào có vectơ thì không thể nhận bài mới."""
    rows = conn.execute(
        "SELECT ea.event_id, a.article_id, a.published_at, v.vec, a.title FROM events e "
        "JOIN event_articles ea ON ea.event_id = e.event_id JOIN articles a ON a.article_id = ea.article_id "
        "JOIN article_embeddings v ON v.article_id = a.article_id AND v.model_version = %s "
        "WHERE e.status <> 'merged' AND e.last_seen >= %s AND e.first_seen <= %s "
        "ORDER BY e.first_seen, e.event_id, a.published_at, a.article_id", (model_version, low, high)).fetchall()
    code: dict[str, int] = {}
    cluster = np.array([code.setdefault(r[0], len(code)) for r in rows], dtype=np.int64)
    E = np.stack([np.frombuffer(r[3], dtype="<f4") for r in rows]) if rows else np.zeros((0, dim), np.float32)
    return Seeds(list(code), cluster, [r[1] for r in rows], [r[2] for r in rows], E, [r[4] for r in rows])


def ensure_terms(conn: psycopg.Connection, version: str, low: datetime, high: datetime, article_ids: Sequence[str],
                 on_progress: Progress | None = None, splitter: Callable[[str], str] | None = None) -> int:
    """Tách từ cho mọi bài đăng trong [low, high] (để đếm IDF) và các bài `article_ids`, nếu chưa có. Bài bị sửa trước khi
    được gán thì tách lại; bài đã gán giữ nguyên."""
    rows = conn.execute(
        "SELECT a.article_id, a.title, a.sapo, a.content_text, a.content_hash FROM articles a "
        "LEFT JOIN article_terms x ON x.article_id = a.article_id AND x.lexical_version = %s "
        "WHERE (a.published_at BETWEEN %s AND %s OR a.article_id = ANY(%s)) "
        "AND (x.article_id IS NULL OR (x.weights IS NULL AND x.content_hash <> a.content_hash)) "
        "ORDER BY a.published_at", (version, low, high, list(article_ids))).fetchall()
    kw = {"splitter": splitter} if splitter else {}
    for k in range(0, len(rows), 200):
        batch = []
        for aid, title, sapo, content, chash in rows[k:k + 200]:
            terms, tf = lexical.term_counts(lexical.tokenize(lexical.doc_text(title, sapo, content), **kw))
            batch.append((aid, version, chash, terms, tf))
        with conn.transaction(), conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO article_terms (article_id, lexical_version, content_hash, terms, tf) VALUES (%s, %s, %s, %s, %s) "
                "ON CONFLICT (article_id, lexical_version) DO UPDATE SET content_hash = EXCLUDED.content_hash, "
                "terms = EXCLUDED.terms, tf = EXCLUDED.tf, weights = NULL, created_at = now()", batch)
        if on_progress is not None:
            on_progress(min(k + 200, len(rows)), len(rows))
    return len(rows)


def tfidf_vectors(conn: psycopg.Connection, article_ids: Sequence[str], published: Sequence[datetime], version: str,
                  idf_days: float, max_df: float, **kw) -> list[lexical.Doc]:
    """(từ, trọng số) của các bài theo đúng thứ tự `article_ids`. Bài đã có trọng số thì dùng lại; chưa có thì tính IDF trên
    các bài đăng trong `idf_days` ngày trước chính nó, rồi lưu."""
    if not article_ids:
        return []
    done = dict(conn.execute(
        "SELECT article_id, published_at FROM articles JOIN article_terms USING (article_id) WHERE lexical_version = %s "
        "AND weights IS NOT NULL AND article_id = ANY(%s)", (version, list(article_ids))).fetchall())
    todo = [(p, a) for a, p in zip(article_ids, published, strict=True) if a not in done]
    if todo:
        low, high = min(todo)[0] - timedelta(days=idf_days), max(todo)[0]
        ensure_terms(conn, version, low, high, [a for _, a in todo], **kw)
        rows = conn.execute(
            "SELECT a.article_id, a.published_at, x.terms, x.tf FROM articles a JOIN article_terms x "
            "ON x.article_id = a.article_id AND x.lexical_version = %s WHERE a.published_at BETWEEN %s AND %s "
            "ORDER BY a.published_at, a.article_id", (version, low, high)).fetchall()
        need = {a for _, a in todo}
        W = lexical.rolling_weights([(r[2], r[3]) for r in rows], np.array([r[1].timestamp() for r in rows]), idf_days,
                                    max_df, rows=[i for i, r in enumerate(rows) if r[0] in need])
        with conn.transaction(), conn.cursor() as cur:
            cur.executemany("UPDATE article_terms SET weights = %s WHERE article_id = %s AND lexical_version = %s",
                            [(w, r[0], version) for r, w in zip(rows, W, strict=True) if w is not None])
    docs = {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT article_id, terms, weights FROM article_terms WHERE lexical_version = %s AND article_id = ANY(%s)",
        (version, list(article_ids)))}
    return [docs[a] for a in article_ids]


def mark_near_duplicates(conn: psycopg.Connection, article_ids: Sequence[str]) -> int:
    """Ghi `articles.dup_group_id` cho các bài mới (và bài cũ trong vòng 1 ngày gần trùng với chúng). Không bỏ bài nào."""
    if not article_ids:
        return 0
    win = timedelta(seconds=near_dup.WINDOW_SECONDS)
    rows = conn.execute(
        "SELECT a.article_id, a.published_at, a.source, a.sapo, a.content_text, a.dup_group_id FROM articles a, "
        "(SELECT min(published_at) AS lo, max(published_at) AS hi FROM articles WHERE article_id = ANY(%s)) r "
        "WHERE a.published_at BETWEEN r.lo - %s AND r.hi + %s ORDER BY a.published_at, a.article_id",
        (list(article_ids), win, win)).fetchall()
    found = near_dup.group([near_dup.Item(r[0], r[1].timestamp(), r[2], near_dup.shingles(r[3], r[4]), r[5]) for r in rows])
    with conn.cursor() as cur:
        cur.executemany("UPDATE articles SET dup_group_id = %s WHERE article_id = %s AND dup_group_id IS NULL",
                        [(g, a) for a, g in found.items()])
    return len(found)
