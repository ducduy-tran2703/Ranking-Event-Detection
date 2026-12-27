"""Kiểm thử luồng kích hoạt Worker tức thời, chuỗi tự động Cào → Worker → Tải lại, và phạm vi đồng bộ RAG."""
from __future__ import annotations

import threading
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import psycopg
import pytest

from apps.api.pipeline_runner import PipelineRunner, get_runner
from eventrank.common import settings_store
from eventrank.rag import auto_sync as A
from eventrank.serving import worker as W
from eventrank.serving import worker_settings as WS

T0 = datetime(2026, 11, 22, 8, 0, tzinfo=UTC)
RAG_CFG = {"index_version": "rag_v1", "chunking": {"max_units": 40, "overlap_units": 8}}


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.t += s


class _MemSettingsConn:
    """Kết nối giả lưu `system_settings` trong RAM để test `load_trigger`/`save_trigger`/`clear_trigger` không cần DB."""

    def __init__(self, *, has_table: bool = True, worker_alive: bool = False) -> None:
        self.has_table = has_table
        self.worker_alive = worker_alive
        self.rows: dict[str, tuple[dict[str, Any], datetime, int | None]] = {}

    def execute(self, sql: str, params=None):
        if "to_regclass('system_settings')" in sql:
            return SimpleNamespace(fetchone=lambda: (self.has_table,))
        if "pg_locks" in sql:
            return SimpleNamespace(fetchone=lambda: (self.worker_alive,))
        if not self.has_table and "system_settings" in sql:
            raise psycopg.errors.UndefinedTable("relation system_settings does not exist")
        if sql.startswith("SELECT value, updated_at, updated_by FROM system_settings"):
            row = self.rows.get(params[0])
            return SimpleNamespace(fetchone=lambda: row)
        if sql.startswith("INSERT INTO system_settings"):
            key, val_jsonb, uid = params
            now = datetime.now(UTC)
            self.rows[key] = (val_jsonb.obj, now, uid)
            return SimpleNamespace(fetchone=lambda: (now, uid))
        if sql.startswith("DELETE FROM system_settings"):
            self.rows.pop(params[0], None)
            return SimpleNamespace(rowcount=1)
        raise AssertionError(f"SQL không mong đợi: {sql}")


# ---------------------------------------------------------------------- WorkerTrigger (worker_settings)
def test_worker_trigger_save_load_clear_memory():
    conn = _MemSettingsConn()
    assert WS.load_trigger(conn) is None

    saved = WS.save_trigger(conn, steps=["embed", "trend"], user_id=7)
    assert saved.request_id and len(saved.request_id) == 12
    assert saved.steps == ["embed", "trend"]
    assert saved.requested_at is not None

    loaded = WS.load_trigger(conn)
    assert loaded is not None
    assert loaded.request_id == saved.request_id
    assert loaded.steps == ["embed", "trend"]

    WS.clear_trigger(conn)
    assert WS.load_trigger(conn) is None


def test_worker_trigger_missing_table_safe():
    conn = _MemSettingsConn(has_table=False)
    assert WS.load_trigger(conn) is None
    WS.clear_trigger(conn)  # không ném UndefinedTable


@pytest.mark.parametrize("bad", [{"steps": ["unknown"]}, {"extra_field": 1}])
def test_worker_trigger_validation_rejects_bad(bad):
    with pytest.raises(ValueError):
        WS.WorkerTrigger(**bad)


def test_db_worker_trigger_roundtrip(pg_conn):
    assert WS.load_trigger(pg_conn) is None
    trig = WS.save_trigger(pg_conn, steps=["recluster", "name"])
    loaded = WS.load_trigger(pg_conn)
    assert loaded is not None and loaded.request_id == trig.request_id and loaded.steps == ["recluster", "name"]
    WS.clear_trigger(pg_conn)
    assert WS.load_trigger(pg_conn) is None


# ---------------------------------------------------------------------- worker.run_steps
def _stub_worker_steps(monkeypatch):
    calls: list[tuple[str, Any]] = []
    monkeypatch.setattr(W.clock, "app_now", lambda conn: T0)
    monkeypatch.setattr(W, "embed_pending", lambda c, k, n, enc, logf: calls.append(("embed", None)) or 3)
    monkeypatch.setattr(W, "recluster", lambda c, k, n, logf: calls.append(("recluster", None)) or 2)
    monkeypatch.setattr(W, "assign_stream", lambda c, k, n, logf: calls.append(("assign_stream", None)) or 4)
    monkeypatch.setattr(W, "name_events", lambda c, k, n, gen, logf: calls.append(("name", None)) or 5)
    monkeypatch.setattr(
        W, "update_trend", lambda c, k, n, changed, logf=print: calls.append(("trend", changed)) or 6
    )
    monkeypatch.setattr(W, "close_stale", lambda c, k, n: calls.append(("close_stale", None)) or 1)
    return calls


def test_run_steps_single_and_ordered(monkeypatch):
    calls = _stub_worker_steps(monkeypatch)
    cfg = SimpleNamespace(cluster={"algo": "pstar_agglo"})

    res = W.run_steps(object(), cfg, steps=["trend", "embed"])
    assert calls == [("embed", None), ("trend", True)]
    assert res == {"embedded": 3, "assigned": 0, "named": 0, "trend_marks": 6, "closed": 0}

    calls.clear()
    res2 = W.run_steps(object(), cfg, steps=["recluster"])
    assert calls == [("recluster", None), ("close_stale", None)]
    assert res2 == {"embedded": 0, "assigned": 2, "named": 0, "trend_marks": 0, "closed": 1}

    calls.clear()
    cfg_sp = SimpleNamespace(cluster={"algo": "pstar_sp"})
    res3 = W.run_steps(object(), cfg_sp, steps=["recluster", "name"])
    assert calls == [("assign_stream", None), ("name", None), ("close_stale", None)]
    assert res3 == {"embedded": 0, "assigned": 4, "named": 5, "trend_marks": 0, "closed": 1}


def test_run_steps_none_or_empty_runs_full_cycle(monkeypatch):
    calls = _stub_worker_steps(monkeypatch)
    cfg = SimpleNamespace(cluster={"algo": "pstar_agglo"})

    res = W.run_steps(object(), cfg, steps=None)
    assert [c[0] for c in calls] == ["embed", "recluster", "name", "trend", "close_stale"]
    assert res == {"embedded": 3, "assigned": 2, "named": 5, "trend_marks": 6, "closed": 1}

    calls.clear()
    res_empty = W.run_steps(object(), cfg, steps=[])
    assert [c[0] for c in calls] == ["embed", "recluster", "name", "trend", "close_stale"]
    assert res_empty == res


def test_run_steps_rejects_invalid_step():
    cfg = SimpleNamespace(cluster={"algo": "pstar_agglo"})
    with pytest.raises(ValueError, match="không hợp lệ"):
        W.run_steps(object(), cfg, steps=["embed", "khong_ton_tai"])


# ---------------------------------------------------------------------- worker.loop_forever nhận trigger
def test_loop_forever_wakes_on_trigger_even_when_paused(monkeypatch):
    conn = _MemSettingsConn()
    WS.save(conn, WS.EventWorkerSettings(enabled=False, interval_seconds=3600))
    clock = _Clock()
    full_runs: list[float] = []
    step_runs: list[tuple[float, list[str]]] = []

    def sleep_and_trigger(s: float) -> None:
        clock.sleep(s)
        # Ở lần ngủ đầu tiên, admin bấm chạy bước embed + name dù worker đang tạm dừng
        if len(clock.sleeps) == 1:
            WS.save_trigger(conn, steps=["embed", "name"])

    W.loop_forever(
        conn,
        SimpleNamespace(worker={"interval_seconds": 3600}),
        run=lambda c, k: full_runs.append(clock.t) or {},
        run_steps_fn=lambda c, k, steps: step_runs.append((clock.t, list(steps))) or {"embedded": 1},
        sleep=sleep_and_trigger,
        clock=clock,
        logf=lambda m: None,
        poll_seconds=3.0,
        max_rounds=3,
    )
    assert full_runs == []
    assert step_runs == [(3.0, ["embed", "name"])]
    assert WS.load_trigger(conn) is None  # đã xoá sau khi nhận


def test_loop_forever_runs_full_cycle_on_none_steps_trigger():
    conn = _MemSettingsConn()
    WS.save(conn, WS.EventWorkerSettings(enabled=False, interval_seconds=60))
    WS.save_trigger(conn, steps=None)
    clock = _Clock()
    full_runs: list[float] = []

    W.loop_forever(
        conn,
        SimpleNamespace(worker={"interval_seconds": 60}),
        run=lambda c, k: full_runs.append(clock.t) or {"embedded": 2},
        sleep=clock.sleep,
        clock=clock,
        logf=lambda m: None,
        poll_seconds=3.0,
        max_rounds=2,
    )
    # Chạy ngay ở vòng 1 (t=0), vòng 2 quay lại trạng thái tạm dừng
    assert full_runs == [0.0]
    assert WS.load_trigger(conn) is None


# ---------------------------------------------------------------------- RAG auto_sync: sync_scope
class _FakeRagConn:
    def __init__(self) -> None:
        self.runs: dict[int, dict[str, Any]] = {}
        self.closed = False

    def execute(self, sql: str, params=None):
        if sql.startswith("SELECT now()"):
            return SimpleNamespace(fetchone=lambda: (T0 + timedelta(minutes=30),))
        if sql.startswith("INSERT INTO worker_runs"):
            rid = len(self.runs) + 1
            self.runs[rid] = {"versions": params[0].obj, "status": "running"}
            return SimpleNamespace(fetchone=lambda: (rid,))
        if sql.startswith("UPDATE worker_runs"):
            status, stats, error, rid = params
            self.runs[rid].update(status=status, stats=stats.obj, error=error)
            return SimpleNamespace(rowcount=1)
        if "pg_try_advisory_lock" in sql:
            return SimpleNamespace(fetchone=lambda: (True,))
        raise AssertionError(sql)

    def close(self) -> None:
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


@pytest.fixture
def rag_env(monkeypatch):
    state = {
        "settings": A.RagSyncSettings(),
        "pending": 10,
        "last": [],
        "crawl_at": T0 + timedelta(minutes=10),
        "busy": False,
    }
    monkeypatch.setattr(A.settings_store, "available", lambda conn: True)
    monkeypatch.setattr(A, "load_settings", lambda conn: settings_store.Stored(state["settings"]))
    monkeypatch.setattr(A, "pending_count", lambda conn, cfg: state["pending"])
    monkeypatch.setattr(A, "recent_runs", lambda conn, limit=5: state["last"])
    monkeypatch.setattr(A, "last_crawl_finished_at", lambda conn: state["crawl_at"])
    monkeypatch.setattr(A, "crawl_in_progress", lambda conn: state["busy"])
    with A.SYNC_LOCK:
        A.SYNC_STATE.update(running=False, last_result=None, last_error=None, trigger=None)
    yield state
    with A.SYNC_LOCK:
        A.SYNC_STATE.update(running=False, last_result=None, last_error=None, trigger=None)


def test_rag_sync_settings_scope_validation():
    assert A.RagSyncSettings().sync_scope == "batch"
    assert A.RagSyncSettings(sync_scope="all_new").sync_scope == "all_new"
    with pytest.raises(ValueError):
        A.RagSyncSettings(sync_scope="everything")


def test_rag_auto_sync_all_new_and_trigger_now_override(rag_env):
    seen_max: list[int | None] = []

    def fake_sync(conn, cfg, **kw):
        seen_max.append(kw["max_articles"])
        return {"ner_articles": 5, "chunks_inserted": 12, "limited": False}

    # 1. Cài đặt mặc định sync_scope='all_new' → max_articles=None
    rag_env["settings"] = A.RagSyncSettings(sync_scope="all_new", max_articles_per_run=150)
    conn1 = _FakeRagConn()
    sched = A.AutoSync(connect=_FakeRagConn, load_config=lambda: RAG_CFG, sync_fn=fake_sync, mem_fn=lambda: 8000)
    sched.started_at = T0
    assert sched.tick(conn1) == A.Decision(True, "ok")
    assert seen_max == [None]
    assert conn1.runs[1]["versions"]["sync_scope"] == "all_new"
    assert conn1.runs[1]["versions"]["max_articles"] is None

    # 2. Cài đặt là 'batch' nhưng bấm trigger_now(sync_scope="all_new") (detached) → max_articles=None
    rag_env["settings"] = A.RagSyncSettings(sync_scope="batch", max_articles_per_run=120)
    done = threading.Event()
    detached_seen: list[int | None] = []

    def fake_sync_detached(conn, cfg, **kw):
        detached_seen.append(kw["max_articles"])
        done.set()
        return {"limited": False}

    sched2 = A.AutoSync(
        connect=_FakeRagConn, load_config=lambda: RAG_CFG, sync_fn=fake_sync_detached, mem_fn=lambda: 8000
    )
    assert sched2.trigger_now(sync_scope="all_new")
    assert done.wait(3.0)
    assert detached_seen == [None]

    # 3. Cài đặt là 'all_new' nhưng bấm trigger_now(sync_scope="batch", max_articles=45) (running loop) → max_articles=45
    rag_env["settings"] = A.RagSyncSettings(mode="off", sync_scope="all_new", max_articles_per_run=200)
    done_loop = threading.Event()
    loop_seen: list[int | None] = []

    def fake_sync_loop(conn, cfg, **kw):
        loop_seen.append(kw["max_articles"])
        done_loop.set()
        return {"limited": False}

    sched3 = A.AutoSync(
        connect=_FakeRagConn,
        load_config=lambda: RAG_CFG,
        sync_fn=fake_sync_loop,
        mem_fn=lambda: 8000,
        poll_seconds=30.0,
    )
    sched3.start()
    try:
        deadline = time.monotonic() + 3.0
        while sched3.last_decision is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert sched3.trigger_now(sync_scope="batch", max_articles=45)
        assert done_loop.wait(3.0)
        assert loop_seen == [45]
    finally:
        sched3.stop()


# ---------------------------------------------------------------------- PipelineRunner
def _fake_app(**state_kw):
    defaults = {
        "store": None,
        "events": None,
        "event_reloader": None,
        "live_cache": ("cached", {}),
        "flow_cache": ("cached", {}),
        "pipeline_runner_enabled": True,
    }
    defaults.update(state_kw)
    return SimpleNamespace(state=SimpleNamespace(**defaults))


def test_pipeline_runner_trigger_worker_queues_when_loop_alive():
    conn = _MemSettingsConn(has_table=True, worker_alive=True)
    app = _fake_app()
    runner = get_runner(app)

    res = runner.trigger_worker(app, conn, steps=["embed", "recluster"], user_id=3)
    assert res["status"] == "queued_for_worker"
    assert res["mode"] == "worker_loop"
    assert res["steps"] == ["embed", "recluster"]
    trig = WS.load_trigger(conn)
    assert trig is not None and trig.steps == ["embed", "recluster"]


def test_pipeline_runner_trigger_worker_alive_without_migration():
    conn = _MemSettingsConn(has_table=False, worker_alive=True)
    app = _fake_app()
    runner = PipelineRunner()

    res = runner.trigger_worker(app, conn, steps=None)
    assert res["status"] == "already_running"
    assert res["mode"] == "worker_loop"


def test_pipeline_runner_trigger_worker_background_and_busy_guard():
    conn = _MemSettingsConn(has_table=True, worker_alive=False)
    started = threading.Event()
    release = threading.Event()
    called: list[Any] = []
    reloaded = {"store": 0, "events": 0}

    def hook(steps):
        called.append(steps)
        started.set()
        release.wait(3.0)

    store = SimpleNamespace(reload=lambda: reloaded.__setitem__("store", reloaded["store"] + 1))
    reloader = SimpleNamespace(check_once=lambda: reloaded.__setitem__("events", reloaded["events"] + 1) or True)
    app = _fake_app(store=store, event_reloader=reloader, worker_run_hook=hook)
    runner = PipelineRunner()

    res1 = runner.trigger_worker(app, conn, steps=["trend"])
    assert res1["status"] == "accepted" and res1["mode"] == "background"
    assert started.wait(3.0)

    res2 = runner.trigger_worker(app, conn, steps=["embed"])
    assert res2["status"] == "already_running" and res2["mode"] == "background"

    release.set()
    runner.stop(timeout=3.0)
    assert not runner.is_worker_busy()
    assert called == [["trend"]]
    assert reloaded == {"store": 1, "events": 1}
    assert app.state.live_cache is None and app.state.flow_cache is None


def test_pipeline_runner_crawl_chain_disabled_does_not_spawn():
    app = _fake_app(pipeline_runner_enabled=False)
    runner = PipelineRunner(crawl_poll_seconds=0.01)
    snap = runner.start_crawl_chain(app, job_id="job-0", sources=["vnexpress"], crawler_base="http://127.0.0.1:8002")
    assert snap["active"] is False and snap["stage"] == "idle"


def test_pipeline_runner_crawl_chain_full_stages():
    stages_seen: list[str] = []
    events_log: list[str] = []
    polls = {"n": 0}

    def fake_crawler_call(base: str, method: str, path: str):
        polls["n"] += 1
        status = "running" if polls["n"] < 2 else "completed"
        return 200, {"items": [{"id": "job-42", "status": status}]}

    runner = PipelineRunner(crawl_poll_seconds=0.01)
    orig_set_chain = runner._set_chain

    def spy_set_chain(**updates):
        orig_set_chain(**updates)
        if "stage" in updates:
            stages_seen.append(updates["stage"])

    runner._set_chain = spy_set_chain  # type: ignore[method-assign]

    def fake_store_reload():
        events_log.append("store_reload")

    def fake_event_reload():
        events_log.append("event_reload")
        return True

    def fake_worker_hook(steps):
        assert steps is None
        events_log.append("worker_run")

    app = _fake_app(
        store=SimpleNamespace(reload=fake_store_reload),
        event_reloader=SimpleNamespace(check_once=fake_event_reload),
        crawler_call=fake_crawler_call,
        worker_run_hook=fake_worker_hook,
        pipeline_runner_enabled=True,
    )

    snap0 = runner.start_crawl_chain(
        app,
        job_id="job-42",
        sources=["vnexpress", "tuoitre"],
        user_id=1,
        crawler_base="http://127.0.0.1:8002",
    )
    assert snap0["active"] is True and snap0["stage"] == "crawling"

    deadline = time.monotonic() + 5.0
    while runner.chain_snapshot()["active"] and time.monotonic() < deadline:
        time.sleep(0.01)

    final = runner.chain_snapshot()
    assert final["active"] is False
    assert final["stage"] == "done"
    assert final["job_id"] == "job-42"
    assert final["finished_at"] is not None
    assert final["error"] is None
    assert stages_seen == ["refreshing", "worker", "reloading", "done"]
    assert events_log == ["store_reload", "worker_run", "store_reload", "event_reload"]
    assert app.state.live_cache is None and app.state.flow_cache is None
    runner.stop(timeout=2.0)


def test_pipeline_runner_crawl_chain_records_safe_error_on_failure():
    def fake_crawler_call(base: str, method: str, path: str):
        return 200, {"items": [{"id": "job-err", "status": "completed"}]}

    def failing_worker(steps):
        raise RuntimeError("thiếu mô hình embedding")

    app = _fake_app(
        crawler_call=fake_crawler_call,
        worker_run_hook=failing_worker,
        pipeline_runner_enabled=True,
    )
    runner = PipelineRunner(crawl_poll_seconds=0.01)
    runner.start_crawl_chain(app, job_id="job-err", sources=["vnexpress"], crawler_base="http://127.0.0.1:8002")

    deadline = time.monotonic() + 5.0
    while runner.chain_snapshot()["active"] and time.monotonic() < deadline:
        time.sleep(0.01)

    final = runner.chain_snapshot()
    assert final["active"] is False
    assert final["stage"] == "failed"
    assert final["error"] == "RuntimeError: thiếu mô hình embedding"
    runner.stop(timeout=2.0)
