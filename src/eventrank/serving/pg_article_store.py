"""Kho bài báo đọc trực tiếp từ bảng `articles` trong Postgres — cùng giao diện với `SilverStore`.

Chỉ đọc. Không có phương thức ghi hay xoá dữ liệu. Không mở connection pool dư thừa nếu không được truyền;
mỗi truy vấn mượn/mở kết nối và đóng sạch trong `with self._conn() as conn:`.
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import psycopg

from eventrank.common import db
from eventrank.lake.reader import ISSUES, SHORT_CONTENT_WORDS, Filters

VN_TZ = timezone(timedelta(hours=7))

_N_WORDS_SQL = (
    "CASE WHEN content_text IS NULL OR btrim(content_text) = '' THEN 0 "
    "ELSE cardinality(regexp_split_to_array(btrim(content_text), '\\s+')) END"
)
_TITLE_WORDS_SQL = (
    "CASE WHEN title IS NULL OR btrim(title) = '' THEN 0 "
    "ELSE cardinality(regexp_split_to_array(btrim(title), '\\s+')) END"
)

PG_ISSUES: dict[str, str] = {
    "missing_author": "(author IS NULL OR btrim(author) = '')",
    "missing_sapo": "(sapo IS NULL OR btrim(sapo) = '')",
    "empty_content": f"({_N_WORDS_SQL}) = 0",
    "short_content": f"({_N_WORDS_SQL}) BETWEEN 1 AND {SHORT_CONTENT_WORDS - 1}",
    "bad_date": "published_at IS NULL",
    "future_date": "published_at > now() + INTERVAL '1 hour'",
    "duplicate_url": "url IN (SELECT url FROM articles GROUP BY url HAVING count(*) > 1)",
    "duplicate_id": "article_id IN (SELECT article_id FROM articles GROUP BY article_id HAVING count(*) > 1)",
}

PG_SORTS: dict[str, str] = {
    "newest": "articles.published_at DESC NULLS LAST, articles.article_id ASC",
    "oldest": "articles.published_at ASC NULLS LAST, articles.article_id ASC",
    "longest": "n_words DESC, articles.published_at DESC NULLS LAST, articles.article_id ASC",
    "shortest": "n_words ASC, articles.published_at DESC NULLS LAST, articles.article_id ASC",
}

_GRANULARITY_FMT: dict[str, str] = {
    "day": "YYYY-MM-DD",
    "hour": "YYYY-MM-DD HH24:00",
}


def build_where(f: Filters) -> tuple[str, list[Any]]:
    """Chuyển `Filters` thành mệnh đề WHERE và tham số `%s` cho Postgres (ngày tính theo giờ Việt Nam)."""
    parts: list[str] = []
    params: list[Any] = []
    if f.source:
        parts.append("source = %s")
        params.append(f.source.strip().lower())
    if f.category:
        parts.append("btrim(category) = %s")
        params.append(f.category.strip())
    if f.q:
        like = f"%{f.q}%"
        parts.append("(title ILIKE %s OR sapo ILIKE %s)")
        params.extend([like, like])
    if f.date_from:
        parts.append("published_at >= (%s::date::timestamp AT TIME ZONE 'Asia/Ho_Chi_Minh')")
        params.append(f.date_from)
    if f.date_to:
        parts.append("published_at < ((%s::date + 1)::timestamp AT TIME ZONE 'Asia/Ho_Chi_Minh')")
        params.append(f.date_to)
    if f.issue:
        if f.issue not in ISSUES or f.issue not in PG_ISSUES:
            raise ValueError(f"issue không hợp lệ: {f.issue}")
        parts.append(PG_ISSUES[f.issue])
    return (" WHERE " + " AND ".join(parts)) if parts else "", params


def _fetch_dicts(conn: psycopg.Connection, sql: str, params: list[Any] | tuple[Any, ...] | None = None) -> list[dict[str, Any]]:
    cur = conn.execute(sql, params) if params is not None else conn.execute(sql)
    cols = [d.name for d in cur.description]
    return [dict(zip(cols, row)) for row in cur.fetchall()]


class PostgresArticleStore:
    """Kho bài báo đọc từ bảng `articles` trong Postgres, tương thích hoàn toàn với `SilverStore`."""

    def __init__(
        self,
        db_url: str | None = None,
        *,
        pool: Any = None,
        connect_fn: Callable[[], psycopg.Connection] | None = None,
        cache_seconds: float = 60.0,
    ) -> None:
        self._db_url = db_url
        self._pool = pool
        self._connect_fn = connect_fn
        self._cache_seconds = max(0.0, float(cache_seconds))
        self._lock = threading.Lock()
        self.loaded_at: datetime | None = None
        self.load_seconds: float | None = None
        self.backend: str = "postgres"
        self._files_cache: tuple[float, list[dict[str, Any]]] | None = None
        self._meta_cache: tuple[float, dict[str, Any]] | None = None
        self._overview_cache: tuple[float, dict[str, Any]] | None = None
        self._quality_cache: tuple[float, dict[str, Any]] | None = None

    @contextmanager
    def _conn(self) -> Iterator[psycopg.Connection]:
        if self._pool is not None:
            with self._pool.connection() as conn:
                yield conn
            return
        if self._connect_fn is not None:
            with self._connect_fn() as conn:
                yield conn
            return
        with db.connect(self._db_url) as conn:
            yield conn

    # ------------------------------------------------------------------ nạp & làm mới
    def reload(self) -> dict[str, Any]:
        """Xoá mọi cache nội bộ, đếm lại bảng `articles` và cập nhật mốc `loaded_at`."""
        with self._lock:
            self._files_cache = None
            self._meta_cache = None
            self._overview_cache = None
            self._quality_cache = None
        t0 = time.perf_counter()
        with self._conn() as conn:
            n = int(conn.execute("SELECT count(*) FROM articles").fetchone()[0])
        elapsed = time.perf_counter() - t0
        now = datetime.now(UTC)
        with self._lock:
            self.loaded_at = now
            self.load_seconds = elapsed
        return {"rows": n, "seconds": round(elapsed, 2), "loaded_at": now}

    def count(self) -> int:
        with self._conn() as conn:
            return int(conn.execute("SELECT count(*) FROM articles").fetchone()[0])

    # ------------------------------------------------------------------ thông tin chung
    def list_files(self, max_age_s: float = 0) -> list[dict[str, Any]]:
        """Tổng hợp mỗi nguồn báo trong `articles` theo khuôn `FileInfo`."""
        now = time.monotonic()
        if max_age_s > 0:
            with self._lock:
                if self._files_cache and now - self._files_cache[0] < max_age_s:
                    return self._files_cache[1]
        with self._conn() as conn:
            rows = _fetch_dicts(
                conn,
                """
                SELECT
                    source,
                    coalesce(
                        sum(
                            octet_length(coalesce(content_text, ''))
                            + octet_length(coalesce(title, ''))
                            + octet_length(coalesce(sapo, ''))
                        ),
                        0
                    )::bigint AS size_bytes,
                    greatest(max(crawled_at), max(updated_at)) AS last_modified
                FROM articles
                GROUP BY source
                ORDER BY source ASC
                """,
            )
        files = [
            {
                "key": f"postgres/articles/{r['source']}",
                "size_bytes": int(r["size_bytes"] or 0),
                "last_modified": r["last_modified"],
            }
            for r in rows
        ]
        with self._lock:
            self._files_cache = (time.monotonic(), files)
        return files

    def freshness(self, max_age_s: float = 60) -> dict[str, Any]:
        """So thời điểm `loaded_at` với thời điểm cập nhật gần nhất theo từng nguồn trong Postgres."""
        files = [f for f in self.list_files(max_age_s=max_age_s) if f["last_modified"] is not None]
        latest = max((f["last_modified"] for f in files), default=None)
        loaded_at = self.loaded_at
        newer = [f["key"] for f in files if loaded_at and f["last_modified"] > loaded_at]
        return {
            "loaded_at": loaded_at,
            "remote_latest_modified": latest,
            "has_newer_data": bool(newer),
            "newer_files": newer,
            "checked_at": datetime.now(UTC),
        }

    def meta(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._cache_seconds > 0:
            with self._lock:
                if self._meta_cache and now - self._meta_cache[0] < self._cache_seconds:
                    return self._meta_cache[1]
        with self._conn() as conn:
            rows_count = int(conn.execute("SELECT count(*) FROM articles").fetchone()[0])
            sources = [
                r["source"]
                for r in _fetch_dicts(
                    conn,
                    "SELECT source FROM articles GROUP BY source ORDER BY count(*) DESC, source ASC",
                )
            ]
            categories = [
                {"source": r["source"], "category": r["category"], "n": int(r["n"])}
                for r in _fetch_dicts(
                    conn,
                    "SELECT source, btrim(category) AS category, count(*)::int AS n "
                    "FROM articles GROUP BY 1, 2 ORDER BY 1, 3 DESC, 2",
                )
            ]
            dr = _fetch_dicts(
                conn,
                """
                SELECT
                    to_char(min(published_at) AT TIME ZONE 'Asia/Ho_Chi_Minh', 'YYYY-MM-DD') AS min_date,
                    to_char(max(published_at) AT TIME ZONE 'Asia/Ho_Chi_Minh', 'YYYY-MM-DD') AS max_date
                FROM articles
                """,
            )[0]
        result = {
            "dataset": "postgres:articles",
            "loaded_at": self.loaded_at,
            "load_seconds": self.load_seconds,
            "rows": rows_count,
            "sources": sources,
            "categories": categories,
            "date_range": {"min_date": dr["min_date"], "max_date": dr["max_date"]},
        }
        if self._cache_seconds > 0:
            with self._lock:
                self._meta_cache = (time.monotonic(), result)
        return result

    # ------------------------------------------------------------------ thống kê
    def overview(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._cache_seconds > 0:
            with self._lock:
                if self._overview_cache and now - self._overview_cache[0] < self._cache_seconds:
                    return self._overview_cache[1]
        with self._conn() as conn:
            per_source_rows = _fetch_dicts(
                conn,
                f"""
                WITH base AS (
                    SELECT
                        source,
                        btrim(category) AS category,
                        author,
                        published_at AT TIME ZONE 'Asia/Ho_Chi_Minh' AS published_vn,
                        {_N_WORDS_SQL} AS n_words
                    FROM articles
                )
                SELECT
                    source,
                    count(*)::int AS articles,
                    count(DISTINCT category)::int AS categories,
                    to_char(min(published_vn), 'YYYY-MM-DD HH24:MI') AS first_published,
                    to_char(max(published_vn), 'YYYY-MM-DD HH24:MI') AS last_published,
                    count(DISTINCT published_vn::date)::int AS active_days,
                    round(
                        100.0 * count(*) FILTER (WHERE author IS NULL OR btrim(author) = '')
                        / NULLIF(count(*), 0),
                        1
                    )::float8 AS pct_missing_author,
                    round(
                        100.0 * count(*) FILTER (WHERE n_words = 0)
                        / NULLIF(count(*), 0),
                        1
                    )::float8 AS pct_empty_content,
                    round(
                        100.0 * count(*) FILTER (WHERE n_words BETWEEN 1 AND {SHORT_CONTENT_WORDS - 1})
                        / NULLIF(count(*), 0),
                        1
                    )::float8 AS pct_short_content,
                    (percentile_cont(0.5) WITHIN GROUP (ORDER BY n_words))::int AS median_words
                FROM base
                GROUP BY source
                ORDER BY articles DESC, source ASC
                """,
            )
            total_row = _fetch_dicts(
                conn,
                f"""
                WITH base AS (
                    SELECT
                        source,
                        btrim(category) AS category,
                        published_at AT TIME ZONE 'Asia/Ho_Chi_Minh' AS published_vn,
                        {_N_WORDS_SQL} AS n_words
                    FROM articles
                )
                SELECT
                    count(*)::int AS articles,
                    count(DISTINCT source)::int AS sources,
                    count(DISTINCT category)::int AS categories,
                    count(DISTINCT published_vn::date)::int AS days,
                    (percentile_cont(0.5) WITHIN GROUP (ORDER BY n_words))::int AS median_words
                FROM base
                """,
            )[0]
        per_source = [
            {
                "source": r["source"],
                "articles": int(r["articles"]),
                "categories": int(r["categories"]),
                "first_published": r["first_published"],
                "last_published": r["last_published"],
                "active_days": int(r["active_days"]),
                "pct_missing_author": round(float(r["pct_missing_author"] or 0.0), 1),
                "pct_empty_content": round(float(r["pct_empty_content"] or 0.0), 1),
                "pct_short_content": round(float(r["pct_short_content"] or 0.0), 1),
                "median_words": int(r["median_words"]) if r["median_words"] is not None else None,
            }
            for r in per_source_rows
        ]
        total = {
            "articles": int(total_row["articles"]),
            "sources": int(total_row["sources"]),
            "categories": int(total_row["categories"]),
            "days": int(total_row["days"]),
            "median_words": int(total_row["median_words"]) if total_row["median_words"] is not None else None,
        }
        result = {"total": total, "per_source": per_source}
        if self._cache_seconds > 0:
            with self._lock:
                self._overview_cache = (time.monotonic(), result)
        return result

    def timeline(self, f: Filters, granularity: str = "day") -> list[dict[str, Any]]:
        fmt = _GRANULARITY_FMT.get(granularity)
        if fmt is None:
            raise ValueError("granularity phải là 'day' hoặc 'hour'")
        where, params = build_where(f)
        cond = f"{where} AND published_at IS NOT NULL" if where else " WHERE published_at IS NOT NULL"
        with self._conn() as conn:
            rows = _fetch_dicts(
                conn,
                f"""
                SELECT
                    to_char(date_trunc(%s, published_at AT TIME ZONE 'Asia/Ho_Chi_Minh'), %s) AS bucket,
                    source,
                    count(*)::int AS n
                FROM articles
                {cond}
                GROUP BY 1, 2
                ORDER BY 1, 2
                """,
                [granularity, fmt, *params],
            )
        return [{"bucket": r["bucket"], "source": r["source"], "n": int(r["n"])} for r in rows]

    def hour_of_day(self, f: Filters) -> list[dict[str, Any]]:
        where, params = build_where(f)
        cond = f"{where} AND published_at IS NOT NULL" if where else " WHERE published_at IS NOT NULL"
        with self._conn() as conn:
            rows = _fetch_dicts(
                conn,
                f"""
                SELECT
                    EXTRACT(HOUR FROM published_at AT TIME ZONE 'Asia/Ho_Chi_Minh')::int AS hour,
                    source,
                    count(*)::int AS n
                FROM articles
                {cond}
                GROUP BY 1, 2
                ORDER BY 1, 2
                """,
                params,
            )
        return [{"hour": int(r["hour"]), "source": r["source"], "n": int(r["n"])} for r in rows]

    def categories(self, f: Filters) -> list[dict[str, Any]]:
        where, params = build_where(f)
        with self._conn() as conn:
            rows = _fetch_dicts(
                conn,
                f"""
                SELECT source, btrim(category) AS category, count(*)::int AS n
                FROM articles
                {where}
                GROUP BY 1, 2
                ORDER BY n DESC, source ASC, category ASC
                """,
                params,
            )
        return [{"source": r["source"], "category": r["category"], "n": int(r["n"])} for r in rows]

    def quality(self) -> dict[str, Any]:
        now = time.monotonic()
        if self._cache_seconds > 0:
            with self._lock:
                if self._quality_cache and now - self._quality_cache[0] < self._cache_seconds:
                    return self._quality_cache[1]
        with self._conn() as conn:
            issues_per_source = _fetch_dicts(
                conn,
                f"""
                WITH dup_urls AS (
                    SELECT url FROM articles GROUP BY url HAVING count(*) > 1
                ),
                dup_ids AS (
                    SELECT article_id FROM articles GROUP BY article_id HAVING count(*) > 1
                ),
                base AS (
                    SELECT
                        a.source,
                        a.author,
                        a.sapo,
                        a.published_at,
                        CASE WHEN a.content_text IS NULL OR btrim(a.content_text) = '' THEN 0
                             ELSE cardinality(regexp_split_to_array(btrim(a.content_text), '\\s+'))
                        END AS n_words,
                        (du.url IS NOT NULL) AS is_dup_url,
                        (di.article_id IS NOT NULL) AS is_dup_id
                    FROM articles a
                    LEFT JOIN dup_urls du ON du.url = a.url
                    LEFT JOIN dup_ids di ON di.article_id = a.article_id
                )
                SELECT
                    source,
                    count(*)::int AS articles,
                    count(*) FILTER (WHERE author IS NULL OR btrim(author) = '')::int AS missing_author,
                    count(*) FILTER (WHERE sapo IS NULL OR btrim(sapo) = '')::int AS missing_sapo,
                    count(*) FILTER (WHERE n_words = 0)::int AS empty_content,
                    count(*) FILTER (WHERE n_words BETWEEN 1 AND {SHORT_CONTENT_WORDS - 1})::int AS short_content,
                    count(*) FILTER (WHERE published_at IS NULL)::int AS bad_date,
                    count(*) FILTER (WHERE published_at > now() + INTERVAL '1 hour')::int AS future_date,
                    count(*) FILTER (WHERE is_dup_url)::int AS duplicate_url,
                    count(*) FILTER (WHERE is_dup_id)::int AS duplicate_id
                FROM base
                GROUP BY source
                ORDER BY articles DESC, source ASC
                """,
            )
            raw_source_values = _fetch_dicts(
                conn,
                """
                SELECT
                    source AS source_raw,
                    source AS source,
                    source AS folder,
                    count(*)::int AS n
                FROM articles
                GROUP BY source
                ORDER BY n DESC, source ASC
                """,
            )
            words_histogram = _fetch_dicts(
                conn,
                f"""
                WITH w AS (
                    SELECT source, {_N_WORDS_SQL} AS n_words
                    FROM articles
                )
                SELECT
                    source,
                    (LEAST((n_words / 100), 20) * 100)::int AS bin,
                    count(*)::int AS n
                FROM w
                GROUP BY 1, 2
                ORDER BY 2, 1
                """,
            )
            title_words_histogram = _fetch_dicts(
                conn,
                f"""
                WITH tw AS (
                    SELECT source, {_TITLE_WORDS_SQL} AS title_words
                    FROM articles
                )
                SELECT
                    source,
                    LEAST(title_words, 40)::int AS words,
                    count(*)::int AS n
                FROM tw
                WHERE title_words >= 1
                GROUP BY 1, 2
                ORDER BY 2, 1
                """,
            )
            duplicate_titles = _fetch_dicts(
                conn,
                """
                SELECT
                    title,
                    count(*)::int AS n,
                    count(DISTINCT source)::int AS sources,
                    array_agg(DISTINCT source ORDER BY source) AS source_list
                FROM articles
                GROUP BY title
                HAVING count(*) > 1
                ORDER BY n DESC, title ASC
                LIMIT 20
                """,
            )
        result = {
            "short_content_words": SHORT_CONTENT_WORDS,
            "issues_per_source": issues_per_source,
            "raw_source_values": raw_source_values,
            "words_histogram": words_histogram,
            "title_words_histogram": title_words_histogram,
            "duplicate_titles": [
                {
                    "title": r["title"],
                    "n": int(r["n"]),
                    "sources": int(r["sources"]),
                    "source_list": list(r["source_list"] or []),
                }
                for r in duplicate_titles
            ],
        }
        if self._cache_seconds > 0:
            with self._lock:
                self._quality_cache = (time.monotonic(), result)
        return result

    # ------------------------------------------------------------------ duyệt bài
    def list_articles(
        self,
        f: Filters,
        page: int = 1,
        page_size: int = 50,
        sort: str = "newest",
    ) -> dict[str, Any]:
        order = PG_SORTS.get(sort)
        if order is None:
            raise ValueError(f"sort không hợp lệ: {sort}")
        page_size = max(1, min(page_size, 200))
        page = max(1, page)
        where, params = build_where(f)
        with self._conn() as conn:
            total = int(conn.execute(f"SELECT count(*) FROM articles{where}", params).fetchone()[0])
            items = _fetch_dicts(
                conn,
                f"""
                SELECT
                    article_id,
                    source,
                    btrim(category) AS category,
                    title,
                    left(sapo, 220) AS sapo,
                    author,
                    to_char(published_at AT TIME ZONE 'Asia/Ho_Chi_Minh', 'YYYY-MM-DD HH24:MI') AS published_at,
                    ({_N_WORDS_SQL})::int AS n_words,
                    url
                FROM articles
                {where}
                ORDER BY {order}
                LIMIT %s OFFSET %s
                """,
                [*params, page_size, (page - 1) * page_size],
            )
        return {"total": total, "page": page, "page_size": page_size, "items": items}

    def urls(self, article_ids: list[str]) -> dict[str, str]:
        """Trả `{article_id: url}` cho danh sách bài trong một truy vấn."""
        if not article_ids:
            return {}
        with self._conn() as conn:
            rows = _fetch_dicts(
                conn,
                "SELECT article_id, url FROM articles WHERE article_id = ANY(%s)",
                [list(article_ids)],
            )
        return {r["article_id"]: r["url"] for r in rows if r["url"]}

    def get_article(self, article_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            rows = _fetch_dicts(
                conn,
                f"""
                SELECT
                    article_id,
                    url,
                    source,
                    source AS source_raw,
                    btrim(category) AS category,
                    title,
                    sapo,
                    author,
                    published_at AS published_at_dt,
                    to_char(published_at AT TIME ZONE 'Asia/Ho_Chi_Minh', 'YYYY-MM-DD HH24:MI:SS') AS published_at,
                    ({_N_WORDS_SQL})::int AS n_words,
                    ({_TITLE_WORDS_SQL})::int AS title_words,
                    content_text,
                    ingested_via AS source_file
                FROM articles
                WHERE article_id = %s
                LIMIT 1
                """,
                [article_id],
            )
        if not rows:
            return None
        row = rows[0]
        dt: datetime | None = row.pop("published_at_dt")
        row["published_at_raw"] = dt.astimezone(VN_TZ).isoformat() if dt is not None else None
        return row
