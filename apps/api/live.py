"""`GET /api/live/overview` và `GET /api/live/flow`: số liệu trực tiếp của máy chủ (Postgres + crawler + RAG).

Chỉ quản trị viên (`admin`) được truy cập — khách trả 401, vai trò khác trả 403.
Logic ở `eventrank.serving.live_stats`; ở đây chỉ có HTTP, kiểm tra nhanh Qdrant/BM25 và bộ đệm ngắn:
- `/api/live/overview`: bộ đệm 15 s cho trang "Dữ liệu máy chủ".
- `/api/live/flow`: bộ đệm 1,5 s cho trang "Luồng hệ thống" (tự cập nhật mỗi 2 s), giữ bản crawler gần nhất tối đa
  60 s để tránh nhấp nháy mất kết nối khi crawler đang bận.
"""
from __future__ import annotations

import logging
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import psycopg
import yaml
from fastapi import APIRouter, HTTPException, Request
from pydantic import ValidationError

from apps.api import schemas
from apps.api.accounts import Admin, Conn
from eventrank.rag import auto_sync as RS
from eventrank.serving import live_stats
from eventrank.serving.db_store import DbEventStore

CACHE_SECONDS = 15.0
FLOW_CACHE_SECONDS = 1.5
CRAWLER_STALE_SECONDS = 60.0
_ROOT = Path(__file__).resolve().parents[2]
_RAG_CONFIG = _ROOT / "configs/rag.yaml"

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/live", tags=["Số liệu trực tiếp"])
_lock = threading.Lock()
_flow_lock = threading.Lock()


def valid_crawler(crawler: dict[str, Any] | None) -> dict[str, Any] | None:
    """Crawler trả trường sai kiểu (ngày không đọc được, id là số, số đếm null…) → coi như không trả lời (None)
    thay vì để response_model ném lỗi 500 cho cả trang."""
    if crawler is None:
        return None
    try:
        schemas.LiveCrawler.model_validate(crawler)
    except ValidationError:
        log.warning("dịch vụ crawler trả dữ liệu sai kiểu; bỏ phần crawler của /api/live/overview")
        return None
    return crawler


def _load_rag_config(st: Any) -> dict[str, Any]:
    cfg = getattr(st, "rag_config", None)
    if isinstance(cfg, dict):
        return cfg
    try:
        return yaml.safe_load(_RAG_CONFIG.read_text("utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}


def _qdrant_ready(st: Any, cfg: dict[str, Any]) -> bool:
    hook = getattr(st, "flow_qdrant_check", None)
    if callable(hook):
        try:
            return bool(hook())
        except Exception:  # noqa: BLE001
            return False
    url = ((cfg.get("dense") or {}).get("url") or "").strip().rstrip("/")
    if not url:
        return False
    try:
        with urllib.request.urlopen(f"{url}/readyz", timeout=0.5) as resp:  # URL nội bộ từ configs/rag.yaml
            return resp.status == 200
    except (OSError, ValueError, urllib.error.URLError):
        return False


def _bm25_ready(st: Any, cfg: dict[str, Any]) -> bool:
    hook = getattr(st, "flow_bm25_check", None)
    if callable(hook):
        try:
            return bool(hook())
        except Exception:  # noqa: BLE001
            return False
    root = ((cfg.get("bm25") or {}).get("root") or "").strip()
    if not root:
        return False
    p = Path(root)
    if not p.is_absolute():
        p = _ROOT / p
    return (p / "CURRENT.json").is_file()


def _crawler_with_stale(st: Any) -> dict[str, Any] | None:
    now = time.monotonic()
    raw = valid_crawler(live_stats.crawler_status(getattr(st, "crawler_url", None), timeout=3.0, jobs_limit=1))
    if raw is not None:
        st.last_good_crawler = (now, raw)
        return {**raw, "stale": False}
    prev = getattr(st, "last_good_crawler", None)
    if prev is not None and now - prev[0] <= CRAWLER_STALE_SECONDS:
        return {**prev[1], "stale": True}
    return None


@router.get("/overview", response_model=schemas.LiveOverview)
def overview(request: Request, conn: Conn, _: Admin) -> Any:
    st = request.app.state
    cached = getattr(st, "live_cache", None)
    if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
        return cached[1]
    with _lock:
        cached = getattr(st, "live_cache", None)
        if cached and time.monotonic() - cached[0] < CACHE_SECONDS:
            return cached[1]
        crawler = valid_crawler(live_stats.crawler_status(getattr(st, "crawler_url", None)))
        try:
            data = live_stats.live_overview(conn, crawler)
        except psycopg.errors.UndefinedTable as exc:     # DB chưa áp migration 001/002/007
            raise HTTPException(503, "Postgres chưa áp đủ migration (make db-migrate).") from exc
        st.live_cache = (time.monotonic(), data)
        return data


@router.get("/flow", response_model=schemas.LiveFlow)
def flow(request: Request, conn: Conn, _: Admin) -> Any:
    st = request.app.state
    cached = getattr(st, "flow_cache", None)
    if cached and time.monotonic() - cached[0] < FLOW_CACHE_SECONDS:
        return cached[1]
    with _flow_lock:
        cached = getattr(st, "flow_cache", None)
        if cached and time.monotonic() - cached[0] < FLOW_CACHE_SECONDS:
            return cached[1]
        crawler = _crawler_with_stale(st)
        cfg = _load_rag_config(st)
        sync_state = RS.state_snapshot()
        rag_info = {
            "qdrant_ok": _qdrant_ready(st, cfg),
            "bm25_ok": _bm25_ready(st, cfg),
            "auto_sync_enabled": bool(getattr(st, "rag_auto_sync_enabled", True) and RS.enabled_from_env()),
            "sync_running": bool(sync_state.get("running")),
        }
        ev = getattr(st, "events", None)
        reloader = getattr(st, "event_reloader", None)
        api_info = {
            "backend": "db" if isinstance(ev, DbEventStore) else ("files" if ev is not None else "none"),
            "data_version": getattr(ev, "data_version", None),
            "reload_seconds": float(reloader.interval) if reloader is not None else None,
        }
        host_hook = getattr(st, "flow_host_resources", None)
        host = host_hook() if callable(host_hook) else live_stats.host_resources()
        try:
            data = live_stats.live_flow(conn, crawler, rag_info, api_info, host=host)
        except psycopg.errors.UndefinedTable as exc:
            raise HTTPException(503, "Postgres chưa áp đủ migration (make db-migrate).") from exc
        st.flow_cache = (time.monotonic(), data)
        return data
