"""Kiểm thử nhanh `GET /api/live/flow` và `eventrank.serving.live_stats.live_flow` / `public_flow`.

Không cần Postgres thật hay mạng: dùng kết nối DB giả + hook trên `app.state`.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import numpy as np
import pytest
from fastapi.testclient import TestClient

from apps.api import accounts, live
from apps.api.main import create_app
from eventrank.accounts.auth import CurrentUser
from eventrank.embeddings.encode import encode
from eventrank.naming import predict as naming_predict
from eventrank.serving import live_stats

NOW = datetime(2026, 12, 21, 15, 0, tzinfo=UTC)
SECRET_ERR = "OperationalError: connection to server at '10.9.8.7', port 5432 failed for /home/hieu/secret.key"

FLOW_COLS = [
    "generated_at", "articles", "new_1h", "last_crawled", "events_open",
    "rag_articles", "rag_chunks", "pending_embed", "worker_alive",
    "w_step", "w_status", "w_at", "w_error",
    "rag_last_status", "rag_last_at",
]

STEP_COLS = [
    "step", "status", "started_at", "finished_at", "stats", "versions", "error", "seconds",
]


class _FakeCursor:
    def __init__(self, cols: list[str], rows: list[tuple]):
        self.description = [SimpleNamespace(name=c) for c in cols]
        self._rows = rows

    def fetchall(self):
        return self._rows


class _FakeConn:
    def __init__(self, row: tuple, step_rows: list[tuple] | None = None):
        self.row = row
        self.step_rows = step_rows or []

    def execute(self, sql, params=None):
        if "DISTINCT ON (step)" in sql:
            return _FakeCursor(STEP_COLS, self.step_rows)
        return _FakeCursor(FLOW_COLS, [self.row])


def _db_row(
    *,
    articles: int = 100,
    new_1h: int = 5,
    events_open: int = 12,
    rag_articles: int = 100,
    rag_chunks: int = 420,
    pending_embed: int = 0,
    worker_alive: bool = True,
    w_step: str | None = "trend",
    w_status: str | None = "ok",
    w_error: str | None = None,
    rag_last_status: str | None = "ok",
) -> tuple:
    return (
        NOW, articles, new_1h, NOW - timedelta(minutes=3), events_open,
        rag_articles, rag_chunks, pending_embed, worker_alive,
        w_step, w_status, NOW - timedelta(minutes=2), w_error,
        rag_last_status, NOW - timedelta(minutes=5),
    )


def _step_row(
    step: str,
    status: str = "ok",
    *,
    stats: dict | None = None,
    versions: dict | None = None,
    error: str | None = None,
    seconds: float | None = 1.2,
) -> tuple:
    started = NOW - timedelta(minutes=3)
    finished = None if status == "running" else started + timedelta(seconds=seconds or 0)
    default_versions = {
        "model_version": "e5_v2_s43",
        "algo_version": "v2",
        "naming_version": "vit5_v1_s42",
        "trend_version": "t2",
    }
    return (step, status, started, finished, stats or {}, versions or default_versions, error, seconds)


def _crawler_payload(*, active_job_id: str | None = None, src_status: str = "completed", errors: list[str] | None = None):
    return {
        "enabled": True,
        "interval_minutes": 30,
        "next_run_at": (NOW + timedelta(minutes=15)).isoformat(),
        "active_job_id": active_job_id,
        "jobs_total": 1,
        "jobs": [{
            "id": active_job_id or "job-1234",
            "trigger": "schedule",
            "status": "running" if active_job_id else "completed",
            "created_at": NOW.isoformat(),
            "started_at": NOW.isoformat(),
            "finished_at": None if active_job_id else NOW.isoformat(),
            "sources": [{
                "source": "tuoitre",
                "status": src_status,
                "phase": "processing" if active_job_id else "done",
                "discovered": 20,
                "processed": 10 if active_job_id else 20,
                "clean": 10,
                "rejected": 0,
                "failed": 1 if errors else 0,
                "inserted": 8,
                "updated": 2,
                "errors": errors or [],
                "n_errors": len(errors or []),
            }],
        }],
    }


ADMIN_USER = CurrentUser(
    user_id=1, email="a@test", display_name="Admin", role="admin",
    email_verified=True, created_at=NOW, session_id=1, csrf_token="tok",
)


def _make_app(store, row: tuple, *, step_rows: list[tuple] | None = None,
              user: CurrentUser | None = ADMIN_USER, qdrant_ok: bool = True, bm25_ok: bool = True):
    app = create_app(store, None)
    app.dependency_overrides[accounts.get_conn] = lambda: _FakeConn(row, step_rows)
    app.dependency_overrides[accounts.optional_user] = lambda: user
    app.state.flow_qdrant_check = lambda: qdrant_ok
    app.state.flow_bm25_check = lambda: bm25_ok
    app.state.flow_host_resources = lambda: {
        "ram_free_mb": 4096, "ram_total_mb": 16384, "swap_used_mb": 128, "load_1m": 0.42,
    }
    return app


def test_live_endpoints_require_admin(store, monkeypatch):
    monkeypatch.setattr(live_stats, "crawler_status", lambda base_url=None, timeout=3.0, jobs_limit=1: _crawler_payload())
    row = _db_row()

    # Khách (chưa đăng nhập) → 401 cho cả /api/live/flow và /api/live/overview
    app = _make_app(store, row, user=None)
    tc = TestClient(app)
    assert tc.get("/api/live/flow").status_code == 401
    assert tc.get("/api/live/overview").status_code == 401

    # Người dùng thường & biên tập viên → 403 cho cả hai endpoint
    for role in ("user", "editor"):
        app.dependency_overrides[accounts.optional_user] = lambda r=role: CurrentUser(
            user_id=2, email=f"{r}@test", display_name=r, role=r,
            email_verified=True, created_at=NOW, session_id=2, csrf_token="tok",
        )
        assert tc.get("/api/live/flow").status_code == 403
        assert tc.get("/api/live/overview").status_code == 403

    # Admin → 200 kèm tài nguyên máy chủ và nguyên văn lỗi
    app.dependency_overrides[accounts.optional_user] = lambda: ADMIN_USER
    r = tc.get("/api/live/flow")
    assert r.status_code == 200, r.text
    assert r.json()["host"] == {"ram_free_mb": 4096, "ram_total_mb": 16384, "swap_used_mb": 128, "load_1m": 0.42}


def test_admin_view_and_public_flow_helper_redaction(store, monkeypatch):
    monkeypatch.setattr(
        live_stats, "crawler_status",
        lambda base_url=None, timeout=3.0, jobs_limit=1: _crawler_payload(src_status="failed", errors=[SECRET_ERR]),
    )
    row = _db_row(worker_alive=True, w_step="embed", w_status="failed", w_error=SECRET_ERR)
    app = _make_app(store, row, user=ADMIN_USER)

    r_adm = TestClient(app).get("/api/live/flow")
    assert r_adm.status_code == 200, r_adm.text
    d_adm = r_adm.json()
    assert d_adm["host"] == {"ram_free_mb": 4096, "ram_total_mb": 16384, "swap_used_mb": 128, "load_1m": 0.42}
    assert "10.9.8.7" in d_adm["worker"]["last_error"]
    assert "10.9.8.7" in d_adm["crawler"]["sources"][0]["errors"][0]

    # Helper public_flow vẫn lọc sạch host và chi tiết lỗi (không sửa bản gốc)
    d_pub = live_stats.public_flow(d_adm)
    assert d_pub["host"] is None
    assert d_pub["worker"]["last_error"] == "OperationalError"
    assert d_pub["crawler"]["sources"][0]["errors"] == ["OperationalError"]
    assert "10.9.8.7" in d_adm["worker"]["last_error"]


def test_stale_crawler_cache_fallback(store, monkeypatch):
    calls = {"n": 0}

    def flaky_crawler(base_url=None, timeout=3.0, jobs_limit=1):
        assert jobs_limit == 1
        calls["n"] += 1
        return _crawler_payload(active_job_id="job-live") if calls["n"] == 1 else None

    monkeypatch.setattr(live_stats, "crawler_status", flaky_crawler)
    app = _make_app(store, _db_row())
    tc = TestClient(app)

    r1 = tc.get("/api/live/flow")
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["crawler"]["reachable"] is True
    assert d1["crawler"]["stale"] is False
    assert d1["crawler"]["status"] == "ok"
    assert d1["crawler"]["active_job_id"] == "job-live"

    # Hết hạn bộ đệm flow (1,5s) nhưng vẫn trong 60s giữ bản crawler gần nhất → stale=True, không nháy off
    app.state.flow_cache = None
    r2 = tc.get("/api/live/flow")
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["crawler"]["stale"] is True
    assert d2["crawler"]["reachable"] is False
    assert d2["crawler"]["status"] == "warn"
    assert d2["crawler"]["active_job_id"] == "job-live"
    assert len(d2["crawler"]["sources"]) == 1

    # Quá 60s mà crawler vẫn tắt → rơi về off
    ts, snap = app.state.last_good_crawler
    app.state.last_good_crawler = (ts - live.CRAWLER_STALE_SECONDS - 5, snap)
    app.state.flow_cache = None
    r3 = tc.get("/api/live/flow")
    assert r3.status_code == 200
    d3 = r3.json()
    assert d3["crawler"]["stale"] is False
    assert d3["crawler"]["reachable"] is False
    assert d3["crawler"]["status"] == "off"
    assert d3["crawler"]["sources"] == []


@pytest.mark.parametrize(
    "case,row_kw,qdrant_ok,bm25_ok,crawler_ok,expected",
    [
        (
            "all_ok",
            {"worker_alive": True, "w_status": "ok", "articles": 100, "rag_articles": 100},
            True, True, True,
            {"overall": "ok", "worker": "ok", "rag": "ok", "crawler": "ok"},
        ),
        (
            "worker_off",
            {"worker_alive": False, "w_status": "ok", "articles": 100, "rag_articles": 100},
            True, True, True,
            {"overall": "warn", "worker": "off", "rag": "ok", "crawler": "ok"},
        ),
        (
            "qdrant_down_rag_warn",
            {"worker_alive": True, "w_status": "ok", "articles": 100, "rag_articles": 100},
            False, True, True,
            {"overall": "warn", "worker": "ok", "rag": "warn", "crawler": "ok"},
        ),
        (
            "both_rag_down_bad",
            {"worker_alive": True, "w_status": "ok", "articles": 100, "rag_articles": 100},
            False, False, True,
            {"overall": "bad", "worker": "ok", "rag": "bad", "crawler": "ok"},
        ),
        (
            "worker_running_active_step",
            {"worker_alive": True, "w_step": "embed", "w_status": "running", "articles": 100, "rag_articles": 100},
            True, True, True,
            {"overall": "ok", "worker": "ok", "rag": "ok", "crawler": "ok"},
        ),
    ],
)
def test_health_computation(store, monkeypatch, case, row_kw, qdrant_ok, bm25_ok, crawler_ok, expected):
    monkeypatch.setattr(
        live_stats, "crawler_status",
        lambda base_url=None, timeout=3.0, jobs_limit=1: _crawler_payload() if crawler_ok else None,
    )
    app = _make_app(store, _db_row(**row_kw), qdrant_ok=qdrant_ok, bm25_ok=bm25_ok)
    r = TestClient(app).get("/api/live/flow")
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["overall"] == expected["overall"], case
    assert d["worker"]["status"] == expected["worker"], case
    assert d["rag"]["status"] == expected["rag"], case
    assert d["crawler"]["status"] == expected["crawler"], case
    if case == "worker_running_active_step":
        assert d["worker"]["active_step"] == "embed"
    if case == "qdrant_down_rag_warn":
        assert d["rag"]["warning"] and "Qdrant" in d["rag"]["warning"]


def test_worker_4_steps_progress_and_redaction(store, monkeypatch):
    monkeypatch.setattr(live_stats, "crawler_status", lambda base_url=None, timeout=3.0, jobs_limit=1: _crawler_payload())
    step_rows = [
        _step_row("trend", "ok", stats={"n_rows": 37, "n_events": 8, "seconds": 0.02}, seconds=0.02),
        _step_row("embed", "running", stats={"done": 128, "total": 256}, seconds=12.4),
        _step_row("name", "failed", stats={}, error=SECRET_ERR, seconds=4.5),
        _step_row("recluster", "ok", stats={"n_new_events": 10, "n_moved": 2, "seconds": 0.7}, seconds=0.7),
    ]
    row = _db_row(pending_embed=42, worker_alive=True, w_step="embed", w_status="running")

    # Admin nhận 4 bước theo đúng thứ tự embed -> recluster -> name -> trend kèm nguyên văn lỗi
    app = _make_app(store, row, step_rows=step_rows, user=ADMIN_USER)
    r_adm = TestClient(app).get("/api/live/flow")
    assert r_adm.status_code == 200, r_adm.text
    d_adm = r_adm.json()
    w = d_adm["worker"]
    assert w["pending_embed"] == 42
    assert [s["step"] for s in w["steps"]] == ["embed", "recluster", "name", "trend"]

    emb, rec, nam, trd = w["steps"]
    assert emb["running"] is True and emb["done"] == 128 and emb["total"] == 256 and emb["pct"] == 50.0
    assert emb["version"] == "e5_v2_s43" and "128/256" in emb["summary"]
    assert rec["pct"] == 100.0 and rec["version"] == "v2" and "10 sự kiện mới" in rec["summary"]
    assert nam["status"] == "bad" and nam["pct"] is None and "10.9.8.7" in nam["error"]
    assert trd["pct"] == 100.0 and trd["version"] == "t2" and "37 dòng" in trd["summary"]

    # public_flow lọc sạch error của từng bước
    d_pub = live_stats.public_flow(d_adm)
    assert d_pub["worker"]["steps"][2]["error"] == "OperationalError"


def test_encode_and_name_jobs_on_progress_callbacks(tmp_path):
    # encode() gọi on_progress sau mỗi chunk
    texts = {f"a{i}": f"Tiêu đề {i}" for i in range(5)}
    enc_ticks: list[tuple[int, int]] = []
    vecs = encode(
        texts, "dummy", "raw", chunk=2,
        encoder=lambda xs: np.ones((len(xs), 4), dtype=np.float32),
        log=lambda _m: None,
        on_progress=lambda d, t: enc_ticks.append((d, t)),
    )
    assert set(vecs) == set(texts)
    assert enc_ticks == [(2, 5), (4, 5), (5, 5)]

    # name_jobs() gọi on_progress(0, total) và sau mỗi batch
    jobs = [
        {"event_id": f"E{i}", "size": 2, "hash": f"h{i}", "src": f"Tin bão số {i} đổ bộ",
         "medoid": f"Tin bão số {i}", "title": f"Tin bão số {i}"}
        for i in range(5)
    ]
    cfg = {**naming_predict.DEFAULTS, "naming_version": "n_test", "model": str(tmp_path), "batch_size": 2}
    name_ticks: list[tuple[int, int]] = []
    rows, stats = naming_predict.name_jobs(
        jobs, cfg,
        generator=lambda xs: [f"Bão số {k}" for k, _ in enumerate(xs)],
        cache=tmp_path / "cache.jsonl",
        log=lambda _m: None,
        on_progress=lambda d, t: name_ticks.append((d, t)),
    )
    assert len(rows) == 5 and stats["n_generated"] == 5
    assert name_ticks == [(0, 5), (2, 5), (4, 5), (5, 5)]


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("https://baochinhphu.vn/tin-1.htm: ValueError: bad date", "ValueError"),
        ("http://qdnd.vn/bai: TimeoutError: timed out", "TimeoutError"),
        ("https://baochinhphu.vn/tin-2.htm: unexpected EOF", "Lỗi tải bài"),
        ("tuoitre: source paused after HTTP block", "Bị chặn / chuyển hướng"),
        ("vnexpress: redirected at sitemap.xml", "Bị chặn / chuyển hướng"),
        ("HTTP 503", "HTTP 503"),
        ("OperationalError: secret host", "OperationalError"),
        ('connection to server at "10.9.8.7" failed: FATAL', "Lỗi"),
        (None, None),
    ],
)
def test_public_error_redaction_clean(raw, expected):
    assert live_stats.public_error(raw) == expected
