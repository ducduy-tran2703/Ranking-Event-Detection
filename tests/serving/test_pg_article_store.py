from __future__ import annotations

import hashlib
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest

from apps.api import schemas
from eventrank.common import db
from eventrank.lake.reader import ISSUES, SHORT_CONTENT_WORDS, Filters
from eventrank.serving.pg_article_store import PG_ISSUES, PostgresArticleStore, build_where


def _aid(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


def _seed_articles(conn) -> dict[str, str]:
    conn.execute(
        """
        INSERT INTO sources (source, display_name) VALUES
            ('vnexpress', 'VnExpress'),
            ('baochinhphu', 'Báo Chính phủ')
        """
    )
    long_text = " ".join(f"tu{i}" for i in range(120))
    short_text = " ".join(f"ngan{i}" for i in range(15))
    long_sapo = "A" * 260
    t_base = datetime(2026, 9, 15, 17, 30, tzinfo=UTC)  # = 2026-09-16 00:30 giờ VN
    t_future = datetime.now(UTC) + timedelta(hours=5)

    rows = [
        # Bài 1: vnexpress, đầy đủ, sapo > 220 ký tự, 120 từ
        (
            _aid("https://vnexpress.net/bai-1"),
            "https://vnexpress.net/bai-1",
            "vnexpress",
            "Thời sự",
            "Tiêu đề chung hai báo",
            long_sapo,
            "Nguyễn Văn A",
            datetime(2026, 9, 15, 10, 0, tzinfo=UTC),  # 2026-09-15 17:00 VN
            long_text,
            "crawler:vnexpress",
        ),
        # Bài 2: vnexpress, thiếu tác giả, nội dung ngắn (15 từ < 80), ngày tương lai
        (
            _aid("https://vnexpress.net/bai-2"),
            "https://vnexpress.net/bai-2",
            "vnexpress",
            "Kinh tế",
            "Giá vàng biến động mạnh hôm nay",
            "",  # missing_sapo
            None,  # missing_author
            t_future,
            short_text,
            "crawler:vnexpress",
        ),
        # Bài 3: baochinhphu, đăng 00:30 giờ VN ngày 16/9 (= 17:30 UTC ngày 15/9), nội dung rỗng
        (
            _aid("https://baochinhphu.vn/bai-3"),
            "https://baochinhphu.vn/bai-3",
            "baochinhphu",
            "Thể thao",
            "Đoàn Thể thao Việt Nam dự ASIAD",
            "Tin tức ASIAD mới nhất",
            None,
            t_base,
            "",  # empty_content
            "import_jsonl",
        ),
        # Bài 4: baochinhphu, trùng tiêu đề với Bài 1 (khác báo), 120 từ
        (
            _aid("https://baochinhphu.vn/bai-4"),
            "https://baochinhphu.vn/bai-4",
            "baochinhphu",
            "Thời sự",
            "Tiêu đề chung hai báo",
            "Sapo bình thường",
            "Trần B",
            datetime(2026, 9, 16, 2, 15, 30, tzinfo=UTC),  # 2026-09-16 09:15:30 VN
            long_text,
            "crawler:baochinhphu",
        ),
    ]
    for aid, url, src, cat, title, sapo, author, pub, content, via in rows:
        chash = hashlib.sha256(f"{title}|{sapo}|{content}".encode()).hexdigest()
        conn.execute(
            """
            INSERT INTO articles (
                article_id, url, source, category, title, sapo, author,
                published_at, content_text, ingested_via, content_hash
            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (aid, url, src, cat, title, sapo, author, pub, content, via, chash),
        )
    return {
        "v1": rows[0][0],
        "v2": rows[1][0],
        "b3": rows[2][0],
        "b4": rows[3][0],
    }


# ---------------------------------------------------------------------- pure tests (không cần DB)
def test_build_where_rong_va_day_du():
    sql, params = build_where(Filters())
    assert sql == ""
    assert params == []

    sql, params = build_where(
        Filters(
            source=" VnExpress ",
            category=" Thời sự ",
            q="asiad",
            date_from="2026-09-16",
            date_to="2026-09-17",
            issue="missing_author",
        )
    )
    assert sql.startswith(" WHERE ")
    assert "source = %s" in sql
    assert "btrim(category) = %s" in sql
    assert "(title ILIKE %s OR sapo ILIKE %s)" in sql
    assert "Asia/Ho_Chi_Minh" in sql
    assert PG_ISSUES["missing_author"] in sql
    assert params == ["vnexpress", "Thời sự", "%asiad%", "%asiad%", "2026-09-16", "2026-09-17"]


def test_build_where_ho_tro_tat_ca_issue_va_tu_choi_issue_sai():
    assert set(PG_ISSUES.keys()) == set(ISSUES.keys())
    for key in ISSUES:
        sql, params = build_where(Filters(issue=key))
        assert sql.startswith(" WHERE ")
        assert params == []
    with pytest.raises(ValueError, match="issue không hợp lệ"):
        build_where(Filters(issue="drop table"))


def test_validate_tham_so_truoc_khi_mo_ket_noi():
    def _never_connect():
        raise AssertionError("Không được mở kết nối DB khi tham số không hợp lệ")

    store = PostgresArticleStore(connect_fn=_never_connect)
    assert store.backend == "postgres"
    assert store.loaded_at is None
    assert store.load_seconds is None

    with pytest.raises(ValueError, match="sort không hợp lệ"):
        store.list_articles(Filters(), sort="1; DROP TABLE articles")
    with pytest.raises(ValueError, match="issue không hợp lệ"):
        store.list_articles(Filters(issue="sql_injection"))
    with pytest.raises(ValueError, match="granularity"):
        store.timeline(Filters(), granularity="minute")
    assert store.urls([]) == {}


class _Col:
    def __init__(self, name: str):
        self.name = name


class _FakeCur:
    def __init__(self, cols: list[str], rows: list[tuple]):
        self.description = [_Col(c) for c in cols]
        self._rows = rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def fetchall(self):
        return list(self._rows)


class _FakePgConn:
    """Kết nối giả để kiểm tra logic truy vấn, cache, freshness và định dạng trả về khi không có Postgres."""

    def __init__(self, handler):
        self._handler = handler
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True

    def execute(self, sql: str, params=None):
        return self._handler(sql, params)


def test_fake_conn_tat_ca_phuong_thuc_va_cache():
    queries: list[tuple[str, object]] = []
    t_old = datetime(2026, 9, 16, 1, 0, tzinfo=UTC)
    t_future = datetime.now(UTC) + timedelta(minutes=10)
    mod_time = [t_old]

    def _handler(sql: str, params=None):
        s = " ".join(sql.split()).lower()
        queries.append((s, params))
        if s.startswith("select count(*) from articles"):
            return _FakeCur(["count"], [(4,)])
        if "greatest(max(crawled_at), max(updated_at))" in s:
            return _FakeCur(
                ["source", "size_bytes", "last_modified"],
                [("vnexpress", 2048, mod_time[0])],
            )
        if "select source from articles group by source" in s:
            return _FakeCur(["source"], [("vnexpress",)])
        if "min(published_at)" in s and "max(published_at)" in s:
            return _FakeCur(["min_date", "max_date"], [("2026-09-15", "2026-09-16")])
        if "select source, btrim(category) as category, count(*)::int as n" in s:
            return _FakeCur(["source", "category", "n"], [("vnexpress", "Thời sự", 4)])
        if "pct_missing_author" in s:
            return _FakeCur(
                [
                    "source", "articles", "categories", "first_published", "last_published",
                    "active_days", "pct_missing_author", "pct_empty_content",
                    "pct_short_content", "median_words",
                ],
                [("vnexpress", 4, 2, "2026-09-15 17:00", "2026-09-16 09:15", 2, 25.0, 0.0, 25.0, 120)],
            )
        if "array_agg(distinct source" in s:
            return _FakeCur(["title", "n", "sources", "source_list"], [("Tiêu đề trùng", 2, 1, ["vnexpress"])])
        if "count(distinct source)::int as sources" in s:
            return _FakeCur(
                ["articles", "sources", "categories", "days", "median_words"],
                [(4, 1, 2, 2, 120)],
            )
        if "date_trunc(%s" in s:
            return _FakeCur(["bucket", "source", "n"], [("2026-09-16", "vnexpress", 2)])
        if "extract(hour from" in s:
            return _FakeCur(["hour", "source", "n"], [(0, "vnexpress", 1)])
        if "dup_urls" in s:
            return _FakeCur(
                [
                    "source", "articles", "missing_author", "missing_sapo", "empty_content",
                    "short_content", "bad_date", "future_date", "duplicate_url", "duplicate_id",
                ],
                [("vnexpress", 4, 1, 1, 0, 1, 0, 0, 0, 0)],
            )
        if "source as source_raw" in s and "source as folder" in s:
            return _FakeCur(["source_raw", "source", "folder", "n"], [("vnexpress", "vnexpress", "vnexpress", 4)])
        if "least((n_words / 100), 20)" in s:
            return _FakeCur(["source", "bin", "n"], [("vnexpress", 100, 3)])
        if "least(title_words, 40)" in s:
            return _FakeCur(["source", "words", "n"], [("vnexpress", 8, 4)])
        if "left(sapo, 220)" in s:
            return _FakeCur(
                ["article_id", "source", "category", "title", "sapo", "author", "published_at", "n_words", "url"],
                [("a" * 64, "vnexpress", "Thời sự", "Tiêu đề", "Sapo", "PV", "2026-09-16 09:15", 120, "https://vnexpress.net/1")],
            )
        if "select article_id, url from articles where article_id = any" in s:
            return _FakeCur(["article_id", "url"], [("a" * 64, "https://vnexpress.net/1")])
        if "ingested_via as source_file" in s:
            return _FakeCur(
                [
                    "article_id", "url", "source", "source_raw", "category", "title", "sapo", "author",
                    "published_at_dt", "published_at", "n_words", "title_words", "content_text", "source_file",
                ],
                [(
                    "a" * 64, "https://vnexpress.net/1", "vnexpress", "vnexpress", "Thời sự",
                    "Tiêu đề", "Sapo", "PV", datetime(2026, 9, 16, 2, 15, 30, tzinfo=UTC),
                    "2026-09-16 09:15:30", 120, 2, "Nội dung", "crawler:vnexpress",
                )],
            )
        raise AssertionError(f"Unexpected SQL: {sql}")

    closed_conns: list[_FakePgConn] = []

    def _connect_fn():
        c = _FakePgConn(_handler)
        closed_conns.append(c)
        return c

    store = PostgresArticleStore(connect_fn=_connect_fn, cache_seconds=60.0)
    reloaded = schemas.ReloadResult.model_validate(store.reload())
    assert reloaded.rows == 4
    assert all(c.closed for c in closed_conns)

    meta = schemas.Meta.model_validate(store.meta())
    assert meta.dataset == "postgres:articles"
    assert meta.rows == 4

    ov1 = store.overview()
    assert schemas.Overview.model_validate(ov1).total.median_words == 120
    assert store.overview() is ov1

    q1 = store.quality()
    assert schemas.Quality.model_validate(q1).short_content_words == SHORT_CONTENT_WORDS
    assert store.quality() is q1

    files1 = store.list_files(max_age_s=60)
    assert files1[0]["key"] == "postgres/articles/vnexpress"
    assert store.list_files(max_age_s=60) is files1

    mod_time[0] = t_future
    fresh = schemas.Freshness.model_validate(store.freshness(max_age_s=0))
    assert fresh.has_newer_data is True
    assert fresh.newer_files == ["postgres/articles/vnexpress"]

    assert schemas.TimelinePoint.model_validate(store.timeline(Filters(), "day")[0]).bucket == "2026-09-16"
    assert schemas.HourPoint.model_validate(store.hour_of_day(Filters())[0]).hour == 0
    assert schemas.CategoryCount.model_validate(store.categories(Filters())[0]).n == 4
    assert schemas.ArticlePage.model_validate(store.list_articles(Filters(), sort="newest")).total == 4
    assert store.urls(["a" * 64]) == {"a" * 64: "https://vnexpress.net/1"}

    detail = schemas.ArticleDetail.model_validate(store.get_article("a" * 64))
    assert detail.published_at == "2026-09-16 09:15:30"
    assert detail.published_at_raw == "2026-09-16T09:15:30+07:00"
    assert detail.source_file == "crawler:vnexpress"

    # reload xoá cache nội bộ
    store.reload()
    assert store.overview() is not ov1
    assert store.quality() is not q1
    assert all(c.closed for c in closed_conns)


# ---------------------------------------------------------------------- Postgres tests (tự mang marker `db`)
def test_bang_articles_rong_khong_chia_cho_khong(pg_conn, pg_url):
    store = PostgresArticleStore(pg_url, cache_seconds=60.0)
    reloaded = schemas.ReloadResult.model_validate(store.reload())
    assert reloaded.rows == 0
    assert store.count() == 0

    meta = schemas.Meta.model_validate(store.meta())
    assert meta.dataset == "postgres:articles"
    assert meta.rows == 0
    assert meta.sources == []
    assert meta.date_range.min_date is None
    assert meta.date_range.max_date is None

    ov = schemas.Overview.model_validate(store.overview())
    assert ov.total.articles == 0
    assert ov.total.median_words is None
    assert ov.per_source == []

    qual = schemas.Quality.model_validate(store.quality())
    assert qual.short_content_words == SHORT_CONTENT_WORDS
    assert qual.issues_per_source == []
    assert qual.duplicate_titles == []

    assert store.list_files() == []
    fresh = schemas.Freshness.model_validate(store.freshness(max_age_s=0))
    assert fresh.has_newer_data is False
    assert fresh.remote_latest_modified is None

    page = schemas.ArticlePage.model_validate(store.list_articles(Filters()))
    assert page.total == 0 and page.items == []
    assert store.timeline(Filters(), "day") == []
    assert store.hour_of_day(Filters()) == []
    assert store.categories(Filters()) == []
    assert store.get_article("khong-ton-tai") is None
    assert store.urls(["a" * 64]) == {}


def test_day_du_api_va_mui_gio_viet_nam(pg_conn, pg_url):
    ids = _seed_articles(pg_conn)
    store = PostgresArticleStore(pg_url, cache_seconds=60.0)
    res = schemas.ReloadResult.model_validate(store.reload())
    assert res.rows == 4
    assert store.count() == 4
    assert store.loaded_at is not None
    assert store.load_seconds is not None

    # meta: không lộ URL DB
    meta = schemas.Meta.model_validate(store.meta())
    assert meta.dataset == "postgres:articles"
    assert pg_url not in meta.dataset
    assert set(meta.sources) == {"vnexpress", "baochinhphu"}
    assert meta.date_range.min_date == "2026-09-15"

    # overview
    ov = schemas.Overview.model_validate(store.overview())
    assert ov.total.articles == 4
    assert ov.total.sources == 2
    by_src = {s.source: s for s in ov.per_source}
    assert by_src["baochinhphu"].pct_empty_content == 50.0
    assert by_src["baochinhphu"].pct_missing_author == 50.0
    assert by_src["vnexpress"].pct_short_content == 50.0
    assert by_src["vnexpress"].pct_missing_author == 50.0
    assert by_src["baochinhphu"].first_published == "2026-09-16 00:30"
    assert by_src["baochinhphu"].last_published == "2026-09-16 09:15"

    # timeline (giờ VN: 17:30 UTC ngày 15/9 phải vào ngày 16/9 giờ 00:00)
    tl_day = [schemas.TimelinePoint.model_validate(r) for r in store.timeline(Filters(source="baochinhphu"), "day")]
    assert [(r.bucket, r.n) for r in tl_day] == [("2026-09-16", 2)]

    tl_hour = [schemas.TimelinePoint.model_validate(r) for r in store.timeline(Filters(source="baochinhphu"), "hour")]
    assert [(r.bucket, r.n) for r in tl_hour] == [("2026-09-16 00:00", 1), ("2026-09-16 09:00", 1)]

    # hour_of_day
    hod = [schemas.HourPoint.model_validate(r) for r in store.hour_of_day(Filters(source="baochinhphu"))]
    assert [(r.hour, r.n) for r in hod] == [(0, 1), (9, 1)]

    # categories
    cats = [schemas.CategoryCount.model_validate(r) for r in store.categories(Filters())]
    assert sum(c.n for c in cats) == 4

    # quality
    qual = schemas.Quality.model_validate(store.quality())
    q_src = {r.source: r for r in qual.issues_per_source}
    assert q_src["vnexpress"].missing_author == 1
    assert q_src["vnexpress"].missing_sapo == 1
    assert q_src["vnexpress"].short_content == 1
    assert q_src["vnexpress"].future_date == 1
    assert q_src["baochinhphu"].empty_content == 1
    assert q_src["baochinhphu"].missing_author == 1
    assert any(d.title == "Tiêu đề chung hai báo" and d.n == 2 and d.sources == 2 for d in qual.duplicate_titles)
    assert all(r.folder == r.source == r.source_raw for r in qual.raw_source_values)
    assert all(b.words >= 1 for b in qual.title_words_histogram)

    # list_articles: lọc theo q + khoảng ngày VN + sapo cắt 220 ký tự
    p_asiad = schemas.ArticlePage.model_validate(
        store.list_articles(Filters(q="asiad", date_from="2026-09-16", date_to="2026-09-16"))
    )
    assert [i.article_id for i in p_asiad.items] == [ids["b3"]]

    p_sapo = schemas.ArticlePage.model_validate(store.list_articles(Filters(source="vnexpress"), sort="longest"))
    assert p_sapo.items[0].article_id == ids["v1"]
    assert len(p_sapo.items[0].sapo or "") == 220

    p_short = schemas.ArticlePage.model_validate(store.list_articles(Filters(), sort="shortest"))
    assert p_short.items[0].article_id == ids["b3"]
    assert p_short.items[0].n_words == 0

    p_oldest = schemas.ArticlePage.model_validate(store.list_articles(Filters(), page=1, page_size=2, sort="oldest"))
    assert p_oldest.total == 4 and len(p_oldest.items) == 2
    assert p_oldest.items[0].article_id == ids["v1"]

    # get_article & urls
    detail = schemas.ArticleDetail.model_validate(store.get_article(ids["b4"]))
    assert detail.published_at == "2026-09-16 09:15:30"
    assert detail.published_at_raw == "2026-09-16T09:15:30+07:00"
    assert detail.source_raw == "baochinhphu"
    assert detail.source_file == "crawler:baochinhphu"
    assert detail.n_words == 120
    assert detail.title_words == 5

    url_map = store.urls([ids["v1"], ids["b3"], "0" * 64])
    assert url_map == {
        ids["v1"]: "https://vnexpress.net/bai-1",
        ids["b3"]: "https://baochinhphu.vn/bai-3",
    }


def test_cache_freshness_va_reload_xoa_cache(pg_conn, pg_url):
    ids = _seed_articles(pg_conn)
    store = PostgresArticleStore(pg_url, cache_seconds=60.0)
    store.reload()

    # list_files cache theo max_age_s
    files_1 = store.list_files(max_age_s=60)
    assert len(files_1) == 2
    assert all(schemas.FileInfo.model_validate(f).key.startswith("postgres/articles/") for f in files_1)
    assert store.list_files(max_age_s=60) is files_1
    assert store.list_files(max_age_s=0) is not files_1

    # overview & quality dùng cache và bị xoá khi reload()
    ov1 = store.overview()
    assert store.overview() is ov1
    q1 = store.quality()
    assert store.quality() is q1

    # Đẩy updated_at của 1 bài sang tương lai → freshness báo có dữ liệu mới
    pg_conn.execute(
        "UPDATE articles SET updated_at = now() + INTERVAL '5 minutes' WHERE article_id = %s",
        (ids["v1"],),
    )
    fresh = schemas.Freshness.model_validate(store.freshness(max_age_s=0))
    assert fresh.has_newer_data is True
    assert fresh.newer_files == ["postgres/articles/vnexpress"]

    # reload xoá cache nội bộ
    store.reload()
    assert store.overview() is not ov1
    assert store.quality() is not q1


def test_ho_tro_pool_connection(pg_conn, pg_url):
    _seed_articles(pg_conn)

    class _MiniPool:
        def __init__(self, url: str):
            self._url = url
            self.calls = 0

        @contextmanager
        def connection(self):
            self.calls += 1
            with db.connect(self._url) as c:
                yield c

    pool = _MiniPool(pg_url)
    store = PostgresArticleStore(pool=pool)
    assert store.count() == 4
    assert pool.calls == 1
