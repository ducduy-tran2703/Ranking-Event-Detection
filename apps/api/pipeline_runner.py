"""Điều phối chạy Worker sự kiện tức thời và chuỗi tự động sau khi bấm "Cào ngay".

Chuỗi tự động: `Cào báo (crawling) → Cập nhật dữ liệu (refreshing) → Worker sự kiện (worker) → Tải lại sự kiện (reloading) → Hoàn tất (done)`.

- `eventrank.serving.worker` được import LƯỜI bên trong luồng nền để không tốn RAM khi khởi động API.
- Khi `worker --loop` đang giữ advisory lock (`WORKER_LOCK`), API ghi tín hiệu `event_worker_trigger` vào
  `system_settings` để tiến trình worker phản hồi trong vài giây thay vì mở tiến trình thứ hai.
- Khi `worker --loop` chưa chạy, API chạy một lượt worker nền (`run_steps`) trong luồng riêng và tự tải lại
  `SilverStore`, `DbEventStore`, xoá cache `/api/live/*` ngay khi xong.
"""
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from eventrank.common import db, settings_store
from eventrank.serving import live_stats
from eventrank.serving import worker_settings as WS
from eventrank.serving.db_store import DbEventStore

log = logging.getLogger(__name__)

WORKER_LOCK = 0x6576656E74776B72        # = eventrank.serving.worker._LOCK_KEY
_DONE_CRAWL_STATUSES = frozenset({"completed", "succeeded", "partial", "failed", "interrupted", "ok"})
_ACTIVE_CRAWL_STATUSES = frozenset({"running", "queued", "pending"})
_RUNNER_LOCK = threading.Lock()


def _safe_error(exc: BaseException) -> str:
    """Thông điệp lỗi gọn, không lộ mật khẩu/URL DB hay nội bộ driver."""
    if type(exc) in (ValueError, RuntimeError):
        return f"{type(exc).__name__}: {exc}"[:300]
    return type(exc).__name__


def _normalize_steps(steps: list[str] | None) -> tuple[list[WS.WorkerStep] | None, list[str]]:
    if not steps:
        return None, list(WS.WORKER_STEPS)
    cleaned = [str(s).strip() for s in steps]
    unknown = [s for s in cleaned if s not in WS.WORKER_STEPS]
    if unknown:
        raise ValueError(f"Bước worker không hợp lệ: {', '.join(unknown)}")
    chosen = set(cleaned)
    ordered: list[WS.WorkerStep] = [s for s in WS.WORKER_STEPS if s in chosen]  # type: ignore[misc]
    return ordered, list(ordered)


def _worker_alive(conn: Any) -> bool:
    if conn is None or not hasattr(conn, "execute"):
        return False
    return bool(conn.execute(
        "SELECT EXISTS (SELECT 1 FROM pg_locks l JOIN pg_database d ON d.oid = l.database "
        "WHERE l.locktype = 'advisory' AND d.datname = current_database() AND l.granted "
        "AND l.classid = %s AND l.objid = %s AND l.objsubid = 1)",
        (WORKER_LOCK >> 32, WORKER_LOCK & 0xFFFFFFFF)).fetchone()[0])


def _extract_jobs(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict):
        return live_stats.crawler_job_items(payload)
    if isinstance(payload, list):
        return [j for j in payload if isinstance(j, dict)]
    return []


class PipelineRunner:
    """Quản lý luồng chạy worker tức thời và chuỗi tự động sau khi cào báo cho một ứng dụng FastAPI."""

    def __init__(self, *, crawl_poll_seconds: float = 3.0, crawl_timeout_seconds: float = 1800.0,
                 worker_wait_timeout_seconds: float = 900.0):
        self._crawl_poll_seconds = float(crawl_poll_seconds)
        self._crawl_timeout_seconds = float(crawl_timeout_seconds)
        self._worker_wait_timeout_seconds = float(worker_wait_timeout_seconds)
        self._stop = threading.Event()

        self._worker_lock = threading.Lock()
        self._worker_running = False
        self._worker_active_steps: list[str] = []
        self._worker_last_error: str | None = None
        self._worker_thread: threading.Thread | None = None

        self._chain_lock = threading.Lock()
        self._chain: dict[str, Any] = {
            "active": False,
            "stage": "idle",
            "job_id": None,
            "started_at": None,
            "updated_at": None,
            "finished_at": None,
            "message": None,
            "error": None,
        }
        self._chain_thread: threading.Thread | None = None

    # ------------------------------------------------------------ trạng thái
    def is_worker_busy(self) -> bool:
        with self._worker_lock:
            return self._worker_running

    def worker_state(self) -> dict[str, Any]:
        with self._worker_lock:
            return {
                "running": self._worker_running,
                "active_steps": list(self._worker_active_steps),
                "last_error": self._worker_last_error,
            }

    def chain_snapshot(self) -> dict[str, Any]:
        with self._chain_lock:
            return dict(self._chain)

    def _set_chain(self, **updates: Any) -> None:
        now = datetime.now(UTC)
        with self._chain_lock:
            self._chain.update(updates)
            self._chain["updated_at"] = now

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        for t in (self._chain_thread, self._worker_thread):
            if t is not None and t.is_alive():
                t.join(timeout=timeout)

    # ------------------------------------------------------------ làm mới dữ liệu API
    def _clear_caches(self, app: Any) -> None:
        app.state.live_cache = None
        app.state.flow_cache = None

    def _refresh_store_only(self, app: Any) -> None:
        st = app.state
        store = getattr(st, "store", None)
        if store is not None and callable(getattr(store, "reload", None)):
            try:
                store.reload()
            except Exception:
                log.warning("không tải lại được SilverStore trong chuỗi tự động", exc_info=True)
        self._clear_caches(app)

    def _refresh_app_data(self, app: Any) -> None:
        self._refresh_store_only(app)
        st = app.state
        reloader = getattr(st, "event_reloader", None)
        if reloader is not None and callable(getattr(reloader, "check_once", None)):
            try:
                reloader.check_once()
            except Exception:
                log.warning("không nạp lại được sự kiện qua EventReloader", exc_info=True)
        else:
            current = getattr(st, "events", None)
            if isinstance(current, DbEventStore):
                try:
                    with db.connect(getattr(st, "db_url", None)) as conn:
                        if DbEventStore.current_version(conn) != current.data_version:
                            st.events = DbEventStore(conn, current.hide_window)
                            st.events_error = None
                except Exception:
                    log.warning("không nạp lại được DbEventStore", exc_info=True)
        self._clear_caches(app)

    # ------------------------------------------------------------ chạy worker tức thời
    def _worker_hook(self, app: Any) -> Callable[[list[WS.WorkerStep] | None], Any] | None:
        hook = getattr(app.state, "worker_run_hook", None) or getattr(app.state, "worker_executor", None)
        return hook if callable(hook) else None

    def _execute_real_worker(self, app: Any, steps: list[WS.WorkerStep] | None) -> None:
        from eventrank.serving import worker as W

        with db.connect(getattr(app.state, "db_url", None)) as conn:
            if not conn.execute("SELECT pg_try_advisory_lock(%s)", (WORKER_LOCK,)).fetchone()[0]:
                log.info("bỏ qua lượt chạy worker nền vì tiến trình worker khác vừa nhận khoá")
                return
            W.fail_stale_runs(conn)
            cfg = W.load_config()
            W.run_steps(conn, cfg, steps=steps, logf=lambda m: log.info("[worker-bg] %s", m))

    def _run_worker_background(self, app: Any, steps: list[WS.WorkerStep] | None,
                               hook: Callable[[list[WS.WorkerStep] | None], Any] | None) -> None:
        try:
            if hook is not None:
                hook(steps)
            else:
                self._execute_real_worker(app, steps)
            self._refresh_app_data(app)
        except Exception as exc:  # luồng nền không làm sập API
            log.exception("lượt chạy worker nền gặp lỗi")
            with self._worker_lock:
                self._worker_last_error = _safe_error(exc)
        finally:
            with self._worker_lock:
                self._worker_running = False
                self._worker_active_steps = []

    def trigger_worker(self, app: Any, conn: Any, *, steps: list[str] | None = None,
                       user_id: int | None = None) -> dict[str, Any]:
        """Chạy worker ngay: gửi trigger tới `worker --loop` nếu đang sống, ngược lại chạy luồng nền trong API."""
        norm_steps, step_list = _normalize_steps(steps)
        if self.is_worker_busy():
            return {
                "status": "already_running",
                "steps": step_list,
                "mode": "background",
                "message": "Đang có một lượt chạy worker nền; đợi lượt hiện tại xong.",
            }
        if _worker_alive(conn):
            if settings_store.available(conn):
                WS.save_trigger(conn, steps=norm_steps, user_id=user_id)
                return {
                    "status": "queued_for_worker",
                    "steps": step_list,
                    "mode": "worker_loop",
                    "message": (f"Đã gửi lệnh chạy ngay ({', '.join(step_list)}) tới tiến trình worker đang hoạt động "
                                "(phản hồi trong vài giây)."),
                }
            return {
                "status": "already_running",
                "steps": step_list,
                "mode": "worker_loop",
                "message": "Tiến trình worker đang chạy nhưng Postgres chưa áp migration 011 để gửi tín hiệu chạy ngay.",
            }
        hook = self._worker_hook(app)
        enabled = getattr(app.state, "pipeline_runner_enabled", True)
        if not enabled and hook is None:
            return {
                "status": "accepted",
                "steps": step_list,
                "mode": "background",
                "message": (f"Đã ghi nhận yêu cầu chạy worker ({', '.join(step_list)}), "
                            "nhưng luồng chạy nền đang tắt trong cấu hình ứng dụng."),
            }
        with self._worker_lock:
            if self._worker_running:
                return {
                    "status": "already_running",
                    "steps": step_list,
                    "mode": "background",
                    "message": "Đang có một lượt chạy worker nền; đợi lượt hiện tại xong.",
                }
            self._worker_running = True
            self._worker_active_steps = list(step_list)
            self._worker_last_error = None
        t = threading.Thread(
            target=self._run_worker_background,
            args=(app, norm_steps, hook),
            name="event-worker-run",
            daemon=True,
        )
        self._worker_thread = t
        t.start()
        return {
            "status": "accepted",
            "steps": step_list,
            "mode": "background",
            "message": (f"Đã bắt đầu chạy worker nền ({', '.join(step_list)}). "
                        "Dữ liệu và sự kiện sẽ tự làm mới sau khi xong."),
        }

    # ------------------------------------------------------------ chuỗi tự động sau "Cào ngay"
    def start_crawl_chain(self, app: Any, *, job_id: str | None, sources: list[str],
                          user_id: int | None = None, crawler_base: str) -> dict[str, Any]:
        """Khởi động chuỗi tự động `crawling → refreshing → worker → reloading → done` sau khi kích hoạt cào báo."""
        now = datetime.now(UTC)
        chain_hook = getattr(app.state, "crawl_chain_hook", None)
        enabled = getattr(app.state, "pipeline_runner_enabled", False)
        if not enabled and not callable(chain_hook):
            with self._chain_lock:
                self._chain = {
                    "active": False,
                    "stage": "idle",
                    "job_id": job_id,
                    "started_at": now,
                    "updated_at": now,
                    "finished_at": now,
                    "message": "Chuỗi tự động sau khi cào đang tắt.",
                    "error": None,
                }
            return self.chain_snapshot()

        n_src = len(sources)
        msg = f"Đang cào {n_src} báo..." if n_src else "Đang cào báo..."
        with self._chain_lock:
            self._chain = {
                "active": True,
                "stage": "crawling",
                "job_id": job_id,
                "started_at": now,
                "updated_at": now,
                "finished_at": None,
                "message": msg,
                "error": None,
            }
        self._stop.clear()
        t = threading.Thread(
            target=self._run_crawl_chain,
            args=(app, job_id, list(sources), user_id, crawler_base, chain_hook),
            name="crawl-pipeline-chain",
            daemon=True,
        )
        self._chain_thread = t
        t.start()
        return self.chain_snapshot()

    def _poll_interval(self, app: Any) -> float:
        override = getattr(app.state, "crawl_poll_seconds", None)
        return float(override) if override is not None else self._crawl_poll_seconds

    def _call_crawler(self, app: Any, base: str, method: str, path: str) -> tuple[int, Any]:
        custom = getattr(app.state, "crawler_call", None)
        if callable(custom):
            return custom(base, method, path)
        from apps.api.system_settings import crawler_call

        return crawler_call(base, method, path)

    def _wait_for_crawl(self, app: Any, crawler_base: str, job_id: str | None) -> bool:
        """Chờ lượt cào kết thúc. Trả True nếu xong bình thường, False nếu bị dừng bởi `self._stop`."""
        poll = self._poll_interval(app)
        deadline = time.monotonic() + self._crawl_timeout_seconds
        consecutive_errors = 0
        missing_without_active = 0
        while not self._stop.is_set():
            try:
                status, payload = self._call_crawler(app, crawler_base, "GET", "/crawl/jobs?limit=5")
                consecutive_errors = 0
            except Exception as exc:  # noqa: BLE001 -- tạm thời mất kết nối crawler thì thử lại vài vòng
                consecutive_errors += 1
                if consecutive_errors >= 5:
                    raise RuntimeError(f"Mất kết nối dịch vụ cào báo khi chờ lượt cào ({type(exc).__name__})") from None
                if self._stop.wait(poll):
                    return False
                continue

            if status != 200:
                consecutive_errors += 1
                if consecutive_errors >= 5:
                    raise RuntimeError(f"Dịch vụ cào báo trả lỗi HTTP {status} khi kiểm tra tiến độ cào")
            else:
                items = _extract_jobs(payload)
                if job_id is not None:
                    matched = next((j for j in items if j.get("id") == job_id), None)
                    if matched is not None:
                        st = str(matched.get("status") or "").lower()
                        if st in _DONE_CRAWL_STATUSES or st not in _ACTIVE_CRAWL_STATUSES:
                            return True
                    else:
                        has_active = any(str(j.get("status") or "").lower() in _ACTIVE_CRAWL_STATUSES for j in items)
                        if not has_active:
                            missing_without_active += 1
                            if missing_without_active >= 2:
                                return True
                        else:
                            missing_without_active = 0
                else:
                    has_active = any(str(j.get("status") or "").lower() in _ACTIVE_CRAWL_STATUSES for j in items)
                    if not has_active:
                        return True

            if time.monotonic() >= deadline:
                raise RuntimeError("Quá thời gian chờ lượt cào báo hoàn tất (30 phút)")
            if self._stop.wait(poll):
                return False
        return False

    def _wait_for_worker_loop(self, app: Any, conn: Any, user_id: int | None) -> bool:
        """Gửi trigger cho `worker --loop` đang chạy và đợi lượt xử lý kết thúc."""
        poll = self._poll_interval(app)
        deadline = time.monotonic() + self._worker_wait_timeout_seconds
        req_id: str | None = None
        if settings_store.available(conn):
            trig = WS.save_trigger(conn, steps=None, user_id=user_id)
            req_id = trig.request_id
        picked_up = req_id is None
        post_pickup_checks = 0
        while not self._stop.is_set():
            if not picked_up:
                cur_trig = WS.load_trigger(conn)
                if cur_trig is None or cur_trig.request_id != req_id:
                    picked_up = True
                    post_pickup_checks = 0
            if picked_up:
                running = bool(conn.execute(
                    "SELECT EXISTS (SELECT 1 FROM worker_runs WHERE step = ANY(%s) AND status = 'running')",
                    (list(WS.WORKER_STEPS),)).fetchone()[0])
                if not running:
                    post_pickup_checks += 1
                    if post_pickup_checks >= 2:
                        return True
                else:
                    post_pickup_checks = 0
            if time.monotonic() >= deadline:
                raise RuntimeError("Quá thời gian chờ worker sự kiện hoàn tất (15 phút)")
            if self._stop.wait(poll):
                return False
        return False

    def _run_worker_for_chain(self, app: Any, user_id: int | None) -> bool:
        hook = self._worker_hook(app)
        if hook is not None:
            while self.is_worker_busy():
                if self._stop.wait(self._poll_interval(app)):
                    return False
            with self._worker_lock:
                self._worker_running = True
                self._worker_active_steps = list(WS.WORKER_STEPS)
                self._worker_last_error = None
            try:
                hook(None)
                return True
            finally:
                with self._worker_lock:
                    self._worker_running = False
                    self._worker_active_steps = []

        with db.connect(getattr(app.state, "db_url", None)) as conn:
            if _worker_alive(conn):
                return self._wait_for_worker_loop(app, conn, user_id)

        while self.is_worker_busy():
            if self._stop.wait(self._poll_interval(app)):
                return False
        with self._worker_lock:
            self._worker_running = True
            self._worker_active_steps = list(WS.WORKER_STEPS)
            self._worker_last_error = None
        try:
            self._execute_real_worker(app, None)
            return True
        finally:
            with self._worker_lock:
                self._worker_running = False
                self._worker_active_steps = []

    def _run_crawl_chain(self, app: Any, job_id: str | None, sources: list[str],
                         user_id: int | None, crawler_base: str, chain_hook: Any) -> None:
        try:
            if callable(chain_hook):
                chain_hook(self, app, job_id=job_id, sources=sources, user_id=user_id, crawler_base=crawler_base)
                return

            if not self._wait_for_crawl(app, crawler_base, job_id):
                self._set_chain(active=False, stage="idle", finished_at=datetime.now(UTC),
                                message="Chuỗi tự động đã dừng do máy chủ tắt.", error=None)
                return

            self._set_chain(stage="refreshing", message="Đang cập nhật dữ liệu kho bài viết...")
            self._refresh_store_only(app)
            if self._stop.is_set():
                self._set_chain(active=False, stage="idle", finished_at=datetime.now(UTC),
                                message="Chuỗi tự động đã dừng do máy chủ tắt.", error=None)
                return

            self._set_chain(stage="worker",
                            message="Đang chạy worker sự kiện (embedding → gom cụm → đặt tên → xu hướng)...")
            if not self._run_worker_for_chain(app, user_id):
                self._set_chain(active=False, stage="idle", finished_at=datetime.now(UTC),
                                message="Chuỗi tự động đã dừng do máy chủ tắt.", error=None)
                return

            self._set_chain(stage="reloading", message="Đang tải lại danh sách sự kiện và chỉ số...")
            self._refresh_app_data(app)

            self._set_chain(
                active=False,
                stage="done",
                finished_at=datetime.now(UTC),
                message="Hoàn tất chuỗi tự động: đã cào báo, chạy worker sự kiện và tải lại dữ liệu.",
                error=None,
            )
        except Exception as exc:  # không làm chết tiến trình API
            log.exception("chuỗi tự động sau khi cào báo gặp lỗi")
            self._set_chain(
                active=False,
                stage="failed",
                finished_at=datetime.now(UTC),
                message="Chuỗi tự động gặp lỗi trong quá trình xử lý.",
                error=_safe_error(exc),
            )


def get_runner(app: Any) -> PipelineRunner:
    """Lấy hoặc tạo lười `PipelineRunner` gắn với `app.state.pipeline_runner`."""
    runner = getattr(app.state, "pipeline_runner", None)
    if runner is not None:
        return runner
    with _RUNNER_LOCK:
        runner = getattr(app.state, "pipeline_runner", None)
        if runner is None:
            runner = PipelineRunner()
            app.state.pipeline_runner = runner
        return runner
