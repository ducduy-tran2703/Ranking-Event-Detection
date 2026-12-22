"""Số liệu trực tiếp của máy chủ cho trang web "Dữ liệu máy chủ" (`GET /api/live/overview`).

Khác `/api/stats/*` (đọc kho Silver tĩnh), mọi số ở đây đọc từ Postgres đang chạy: bài crawler vừa nạp, các lượt
cào (`crawl_runs`), các bước worker (`worker_runs`), lớp sự kiện, chỉ mục RAG và dung lượng bảng. Thêm phần lịch cào
của dịch vụ crawler (:8002) nếu dịch vụ đó trả lời; không trả lời thì phần đó là None, phần còn lại vẫn có.

Mốc thời gian là `now()` của Postgres (giờ thật). Đồng hồ ở chế độ replay thì `clock_mode = "replay"` và web ghi chú
rằng các cửa sổ 1h/24h vẫn tính theo giờ thật (riêng số "mới 1h/24h" của từng báo đi theo `ingest status`).

Đo trên DB chính 10/11/2026 (30.161 bài, 20.987 sự kiện): ~0,4 s khi bộ đệm Postgres đã nóng, 3,4 s lần đầu (lạnh);
API giữ kết quả 15 s.
Không đếm số từ của thân bài: quét `content_text` mất ~9 s.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import psycopg
import yaml

from eventrank.ingest.clock import read_clock
from eventrank.ingest.status import source_status

HOURS = 48                      # cột theo giờ: 48 giờ gần nhất, tính cả giờ hiện tại
DAYS = 14                       # bảng nhiệt theo ngày đăng
EVENT_WINDOW_DAYS = 7           # phân bố sự kiện: sự kiện có bài trong 7 ngày qua (bằng pending_max_age_days)
RECENT_CRAWL_RUNS = 40
RECENT_WORKER_RUNS = 120        # đủ cho ~30 vòng đầy đủ embed → recluster → name → trend (không gồm rag_sync:
                                # bộ lập lịch RAG ghi cùng bảng nhưng không thuộc vòng worker sự kiện)
WORKER_ROUNDS = 20
TOP_EVENTS = 10
CRAWLER_JOBS = 5
WORKER_LOCK = 0x6576656E74776B72        # = eventrank.serving.worker._LOCK_KEY (không import worker: nặng RAM)
EVENT_STEPS = ("embed", "recluster", "name", "trend")
FlowStatus = Literal["ok", "warn", "bad", "off"]
FLAGS = ("missing_author", "no_body", "short_body", "missing_sapo")
SIZE_BUCKETS = ((1, 1), (2, 2), (3, 3), (4, 5), (6, 9), (10, 19), (20, None))
TABLES = ("articles", "article_embeddings", "events", "event_articles", "event_names", "event_assignment_log",
          "trend_scores", "article_ner", "rag_chunks", "crawl_runs", "worker_runs")


def _rows(conn: psycopg.Connection, sql: str, params: Any = None) -> list[dict[str, Any]]:
    cur = conn.execute(sql, params)
    cols = [d.name for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _series(rows: list[dict[str, Any]], key: str, slots: list, slot_key: str = "slot") -> dict[str, list[int]]:
    """{source: [đếm theo từng slot]} — slot không có bài là 0."""
    index = {s: i for i, s in enumerate(slots)}
    out: dict[str, list[int]] = {}
    for r in rows:
        i = index.get(r[slot_key])
        if i is not None:
            out.setdefault(r["source"], [0] * len(slots))[i] = int(r[key])
    return out


def _totals(conn: psycopg.Connection) -> dict[str, Any]:
    t = _rows(conn, """
        SELECT (SELECT count(*) FROM articles) AS articles,
               (SELECT count(*) FROM articles WHERE crawled_at >= now() - interval '1 hour') AS new_1h,
               (SELECT count(*) FROM articles WHERE crawled_at >= now() - interval '24 hours') AS new_24h,
               (SELECT min(published_at) FROM articles) AS first_published,
               (SELECT max(published_at) FROM articles) AS last_published,
               (SELECT max(crawled_at) FROM articles) AS last_crawled,
               (SELECT count(*) FROM article_embeddings) AS embedded,
               (SELECT count(*) FROM articles a WHERE NOT EXISTS
                    (SELECT 1 FROM article_embeddings e WHERE e.article_id = a.article_id)) AS not_embedded,
               (SELECT count(DISTINCT article_id) FROM event_articles) AS in_events,
               (SELECT count(DISTINCT article_id) FROM rag_chunks) AS rag_articles,
               (SELECT count(*) FROM rag_chunks) AS rag_chunks,
               (SELECT count(*) FROM events WHERE created_at >= now() - interval '24 hours'
                                              AND status <> 'merged') AS events_new_24h,
               pg_database_size(current_database()) AS db_bytes
    """)[0]
    t["events_by_status"] = {r["status"]: int(r["n"]) for r in
                             _rows(conn, "SELECT status, count(*) AS n FROM events GROUP BY status")}
    return t


def _sources(conn: psycopg.Connection) -> list[dict[str, Any]]:
    flags = {r["source"]: r for r in _rows(conn, f"""
        SELECT source, {", ".join(f"count(*) FILTER (WHERE '{f}' = ANY(quality_flags)) AS {f}" for f in FLAGS)},
               min(published_at) AS first_published
        FROM articles GROUP BY source""")}
    runs = {r["source"]: r for r in _rows(conn, """
        SELECT source, count(*) AS runs_24h,
               count(*) FILTER (WHERE status IN ('failed', 'blocked')) AS failed_24h,
               coalesce(sum(n_seen), 0) AS seen_24h, coalesce(sum(n_rejected), 0) AS rejected_24h
        FROM crawl_runs WHERE started_at >= now() - interval '24 hours' GROUP BY source""")}
    names = {r["source"]: r["display_name"] for r in _rows(conn, "SELECT source, display_name FROM sources")}
    out = []
    for s in source_status(conn):
        f, r = flags.get(s["source"], {}), runs.get(s["source"], {})
        out.append({
            "source": s["source"], "display_name": names.get(s["source"], s["source"]),
            "total": int(s["total"] or 0), "new_1h": int(s["new_1h"] or 0), "new_24h": int(s["new_24h"] or 0),
            "first_published": f.get("first_published"), "last_published": s["last_published"],
            "last_crawled": s["last_crawled"], "last_run_at": s["last_started"], "last_run_status": s["last_status"],
            "last_error": s["last_error"] if s["last_status"] in ("failed", "blocked") else None,
            "stuck": bool(s["stuck"]),
            "runs_24h": int(r.get("runs_24h", 0)), "failed_24h": int(r.get("failed_24h", 0)),
            "seen_24h": int(r.get("seen_24h", 0)), "rejected_24h": int(r.get("rejected_24h", 0)),
            "flags": {k: int(f.get(k, 0)) for k in FLAGS},
        })
    return out


def _hourly(conn: psycopg.Connection, now: datetime) -> dict[str, Any]:
    end = now.replace(minute=0, second=0, microsecond=0)
    hours = [end - timedelta(hours=HOURS - 1 - i) for i in range(HOURS)]
    start = hours[0]
    q = "SELECT source, date_trunc('hour', {col}) AS slot, count(*) AS n FROM articles " \
        "WHERE {col} >= %(start)s GROUP BY 1, 2"
    ingested = _series(_rows(conn, q.format(col="crawled_at"), {"start": start}), "n", hours)
    published = _series(_rows(conn, q.format(col="published_at"), {"start": start}), "n", hours)
    created = [0] * HOURS
    for r in _rows(conn, "SELECT date_trunc('hour', created_at) AS slot, count(*) AS n FROM events "
                         "WHERE created_at >= %(start)s AND status <> 'merged' GROUP BY 1", {"start": start}):
        if r["slot"] in hours:
            created[hours.index(r["slot"])] = int(r["n"])
    sources = sorted(set(ingested) | set(published))
    return {"hours": hours, "events_created": created,
            "series": [{"source": s, "ingested": ingested.get(s, [0] * HOURS),
                        "published": published.get(s, [0] * HOURS)} for s in sources]}


def _daily(conn: psycopg.Connection) -> dict[str, Any]:
    rows = _rows(conn, """
        SELECT source, (published_at AT TIME ZONE 'Asia/Ho_Chi_Minh')::date AS slot, count(*) AS n
        FROM articles
        WHERE published_at >= ((now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date - %(back)s) AT TIME ZONE 'Asia/Ho_Chi_Minh'
        GROUP BY 1, 2""", {"back": DAYS - 1})
    today = conn.execute("SELECT (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date").fetchone()[0]
    days = [today - timedelta(days=DAYS - 1 - i) for i in range(DAYS)]
    counts = _series(rows, "n", days)
    return {"days": days, "series": [{"source": s, "counts": c} for s, c in sorted(counts.items())]}


def _crawl_runs(conn: psycopg.Connection) -> list[dict[str, Any]]:
    return _rows(conn, """
        SELECT run_id, source, crawler, started_at, finished_at, status, n_seen, n_new, n_updated, n_unchanged,
               n_rejected, reject_reasons, left(error, 300) AS error,
               extract(epoch FROM finished_at - started_at)::float8 AS seconds
        FROM crawl_runs ORDER BY started_at DESC LIMIT %s""", (RECENT_CRAWL_RUNS,))


def group_rounds(runs: list[dict[str, Any]], limit: int = WORKER_ROUNDS) -> list[dict[str, Any]]:
    """Gom các dòng `worker_runs` thành vòng worker (embed → recluster → name → trend, bước không có việc thì
    không ghi dòng). Vòng mới bắt đầu khi gặp `embed`, khi bước đã có trong vòng hiện tại, hoặc khi cách đầu vòng
    quá 10 phút. `runs` có thể ở bất kỳ thứ tự nào; trả về vòng mới nhất trước."""
    rounds: list[dict[str, Any]] = []
    for r in sorted(runs, key=lambda x: (x["started_at"], x["run_id"])):
        cur = rounds[-1] if rounds else None
        if (cur is None or r["step"] in ("embed", "import") or r["step"] in cur["steps"]
                or (r["started_at"] - cur["started_at"]).total_seconds() > 600):
            cur = {"started_at": r["started_at"], "finished_at": r["finished_at"], "status": "ok", "steps": {}}
            rounds.append(cur)
        cur["steps"][r["step"]] = {"run_id": r["run_id"], "status": r["status"], "seconds": r["seconds"],
                                   "stats": r["stats"] or {}, "error": r["error"]}
        if r["finished_at"] and (cur["finished_at"] is None or r["finished_at"] > cur["finished_at"]):
            cur["finished_at"] = r["finished_at"]
        if r["status"] == "failed" or (r["status"] == "running" and cur["status"] == "ok"):
            cur["status"] = r["status"]
    return rounds[::-1][:limit]


def _worker(conn: psycopg.Connection) -> dict[str, Any]:
    runs = _rows(conn, """
        SELECT run_id, step, status, started_at, finished_at, stats, left(error, 300) AS error,
               extract(epoch FROM finished_at - started_at)::float8 AS seconds
        FROM worker_runs WHERE step <> 'rag_sync' ORDER BY started_at DESC LIMIT %s""", (RECENT_WORKER_RUNS,))
    last = _rows(conn, """
        SELECT DISTINCT ON (step) step, status, started_at, finished_at
        FROM worker_runs ORDER BY step, started_at DESC""")
    day = _rows(conn, """
        SELECT count(*) FILTER (WHERE step = 'embed' AND status = 'ok') AS rounds_24h,
               count(*) FILTER (WHERE status = 'failed') AS failed_24h,
               coalesce(sum((stats->>'n_articles')::int) FILTER (WHERE step = 'embed'), 0) AS embedded_24h,
               coalesce(sum((stats->>'n_new_events')::int) FILTER (WHERE step = 'recluster'), 0) AS new_events_24h,
               coalesce(sum((stats->>'n_moved')::int) FILTER (WHERE step = 'recluster'), 0) AS moved_24h,
               coalesce(sum((stats->>'n_merged')::int) FILTER (WHERE step = 'recluster'), 0) AS merged_24h,
               coalesce(sum((stats->>'n_generated')::int) FILTER (WHERE step = 'name'), 0) AS named_24h
        FROM worker_runs WHERE started_at >= now() - interval '24 hours'""")[0]
    return {"last_by_step": last, "rounds": group_rounds(runs), **{k: int(v) for k, v in day.items()}}


def _events(conn: psycopg.Connection) -> dict[str, Any]:
    win = {"days": EVENT_WINDOW_DAYS}
    base = ("FROM events WHERE status NOT IN ('merged', 'hidden') "
            "AND last_seen >= now() - make_interval(days => %(days)s)")
    size_case = " ".join(
        f"WHEN size BETWEEN {lo} AND {hi} THEN {i}" if hi else f"WHEN size >= {lo} THEN {i}"
        for i, (lo, hi) in enumerate(SIZE_BUCKETS))
    by_size = {r["b"]: r for r in _rows(
        conn, f"SELECT CASE {size_case} END AS b, count(*) AS n, sum(size) AS articles {base} GROUP BY 1", win)}
    size_hist = [{"label": str(lo) if lo == hi else (f"{lo}–{hi}" if hi else f"≥ {lo}"),
                  "events": int(by_size.get(i, {}).get("n", 0)), "articles": int(by_size.get(i, {}).get("articles") or 0)}
                 for i, (lo, hi) in enumerate(SIZE_BUCKETS)]
    sources_hist = [{"n_sources": int(r["n_sources"]), "events": int(r["n"])}
                    for r in _rows(conn, f"SELECT n_sources, count(*) AS n {base} GROUP BY 1 ORDER BY 1", win)]
    naming = {r["name_source"]: int(r["n"]) for r in
              _rows(conn, f"SELECT name_source, count(*) AS n {base} AND size >= 2 GROUP BY 1", win)}
    categories = [{"category": r["c"], "events": int(r["n"]), "articles": int(r["a"])} for r in _rows(
        conn, f"SELECT coalesce(category_std, 'Chưa phân loại') AS c, count(*) AS n, sum(size) AS a {base} "
              "AND size >= 2 GROUP BY 1 ORDER BY 3 DESC LIMIT 12", win)]
    top = _rows(conn, f"""
        SELECT event_id, display_name, status, size, n_sources, sources, first_seen, last_seen, category_std,
               peak_score
        {base} AND last_seen >= now() - interval '24 hours'
        ORDER BY n_sources DESC, size DESC, last_seen DESC LIMIT %(top)s""", {**win, "top": TOP_EVENTS})
    multi = sum(r["events"] for r in sources_hist if r["n_sources"] >= 2)
    return {"window_days": EVENT_WINDOW_DAYS, "size_hist": size_hist, "sources_hist": sources_hist,
            "naming": naming, "categories": categories, "top": top,
            "total": sum(b["events"] for b in size_hist), "multi_source": multi}


def _tables(conn: psycopg.Connection) -> list[dict[str, Any]]:
    out = []
    for t in TABLES:
        n, size = conn.execute(f"SELECT (SELECT count(*) FROM {t}), pg_total_relation_size(%s::regclass)",
                               (t,)).fetchone()
        out.append({"table": t, "rows": int(n), "bytes": int(size)})
    return out


def _http_json(url: str, timeout: float) -> Any:
    with urllib.request.urlopen(url, timeout=timeout) as resp:      # URL nội bộ (CRAWLER_URL), không phải URL người dùng
        return json.load(resp)


def crawler_job_items(jobs: dict[str, Any]) -> list[dict[str, Any]]:
    """`items` của `GET /crawl/jobs`, bỏ phần tử không phải object."""
    items = jobs.get("items")
    return [j for j in items if isinstance(j, dict)] if isinstance(items, list) else []


def format_crawler_job(j: dict[str, Any]) -> dict[str, Any]:
    """Một job của dịch vụ crawler (`GET /crawl/jobs`) → dạng gọn cho web (LiveCrawlerJob)."""
    per = []
    results = j.get("results")
    for src, r in sorted(results.items() if isinstance(results, dict) else []):
        if not isinstance(r, dict):
            continue
        dbr = r.get("db") if isinstance(r.get("db"), dict) else {}
        per.append({"source": src, "status": r.get("status"), "phase": r.get("phase"),
                    "discovered": r.get("discovered", 0), "processed": r.get("processed", 0),
                    "clean": r.get("clean", 0), "rejected": r.get("rejected", 0), "failed": r.get("failed", 0),
                    "inserted": dbr.get("inserted", 0), "updated": dbr.get("updated", 0),
                    "errors": [str(e)[:240] for e in (r.get("errors") or [])[:3]],
                    "n_errors": len(r.get("errors") or [])})
    return {"id": j.get("id"), "trigger": j.get("trigger"), "status": j.get("status"),
            "created_at": j.get("created_at"), "started_at": j.get("started_at"),
            "finished_at": j.get("finished_at"), "sources": per}


def crawler_status(
    base_url: str | None = None,
    timeout: float = 3.0,
    jobs_limit: int = CRAWLER_JOBS,
) -> dict[str, Any] | None:
    """Lịch cào và vài job gần nhất từ dịch vụ crawler (:8002). Dịch vụ không chạy → None."""
    base = (base_url or os.environ.get("CRAWLER_URL") or "http://127.0.0.1:8002").rstrip("/")
    try:
        sched = _http_json(f"{base}/crawl/schedule", timeout)
        jobs = _http_json(f"{base}/crawl/jobs?limit={jobs_limit}", timeout)
    except (OSError, ValueError, urllib.error.URLError):
        return None
    if not isinstance(sched, dict) or not isinstance(jobs, dict):       # crawler phiên bản khác/hỏng: coi như không có
        return None
    try:
        items = [format_crawler_job(j) for j in crawler_job_items(jobs)]
    except (AttributeError, TypeError, ValueError):
        return None
    interval, total, active = sched.get("interval_minutes"), jobs.get("total"), sched.get("active_job_id")
    return {"enabled": bool(sched.get("enabled")), "interval_minutes": interval if isinstance(interval, int) else None,
            "next_run_at": sched.get("next_run_at"), "active_job_id": active if isinstance(active, str) else None,
            "jobs_total": total if isinstance(total, int) else len(items), "jobs": items}


_ERROR_HEAD = re.compile(r"(?:[A-Za-z_]\w{0,80}(?=:|$)|HTTP \d{3}\b)")
_ERROR_EMBEDDED = re.compile(r":\s*([A-Za-z_]\w*(?:Error|Exception|Incomplete))\b")


def public_error(error: str | None) -> str | None:
    """Lỗi cho người không phải admin: chỉ tên lớp lỗi (worker/crawler ghi `"<Lớp>: <chi tiết>"`) hoặc "HTTP 503";
    phần chi tiết (đường dẫn máy, host/user Postgres, URL…) bỏ đi. Dạng khác → "Lỗi"."""
    if not error:
        return error
    s = error.strip()
    if "HTTP block" in s or "redirected at" in s:
        return "Bị chặn / chuyển hướng"
    if s.startswith(("http://", "https://")):
        m = _ERROR_EMBEDDED.search(s)
        return m.group(1) if m else "Lỗi tải bài"
    m = _ERROR_HEAD.match(s)
    return m.group(0) if m else "Lỗi"


def public_view(data: dict[str, Any]) -> dict[str, Any]:
    """Bản sao `live_overview` cho khách/người không phải admin: mọi cột lỗi qua `public_error` (không sửa `data`)."""
    out = {**data,
           "sources": [{**s, "last_error": public_error(s.get("last_error"))} for s in data["sources"]],
           "crawl_runs": [{**r, "error": public_error(r.get("error"))} for r in data["crawl_runs"]],
           "worker": {**data["worker"], "rounds": [
               {**rd, "steps": {k: {**st, "error": public_error(st.get("error"))} for k, st in rd["steps"].items()}}
               for rd in data["worker"]["rounds"]]}}
    crawler = data.get("crawler")
    if crawler:
        out["crawler"] = {**crawler, "jobs": [
            {**j, "sources": [{**s, "errors": [public_error(e) for e in s.get("errors") or []]} for s in j["sources"]]}
            for j in crawler["jobs"]]}
    return out


def live_overview(conn: psycopg.Connection, crawler: dict[str, Any] | None = None) -> dict[str, Any]:
    now = conn.execute("SELECT now()").fetchone()[0]
    return {"generated_at": now, "clock_mode": read_clock(conn).mode, "totals": _totals(conn),
            "sources": _sources(conn), "hourly": _hourly(conn, now), "daily": _daily(conn),
            "crawl_runs": _crawl_runs(conn), "worker": _worker(conn), "events": _events(conn),
            "tables": _tables(conn), "crawler": crawler}


# ---------------------------------------------------------------------- luồng hệ thống nhẹ (GET /api/live/flow)
def host_resources() -> dict[str, Any] | None:
    """Đọc nhanh RAM, swap và load 1 phút trên Linux (/proc/meminfo). Hệ điều hành khác hoặc lỗi → None."""
    try:
        mem: dict[str, int] = {}
        with open("/proc/meminfo", encoding="utf-8") as fh:
            for line in fh:
                key, _, rest = line.partition(":")
                if key in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree"):
                    mem[key] = int(rest.strip().split()[0])
        ram_total_mb = mem["MemTotal"] // 1024
        ram_free_mb = mem["MemAvailable"] // 1024
        swap_used_mb = max(0, (mem.get("SwapTotal", 0) - mem.get("SwapFree", 0)) // 1024)
        load_1m = round(os.getloadavg()[0], 2)
    except (OSError, AttributeError, KeyError, ValueError):
        return None
    return {"ram_free_mb": ram_free_mb, "ram_total_mb": ram_total_mb,
            "swap_used_mb": swap_used_mb, "load_1m": load_1m}


_ROOT = Path(__file__).resolve().parents[3]
_CLUSTERING_CFG = _ROOT / "configs/clustering.yaml"
_CLUSTERING_MV_CACHE: str | None = None
_STEP_VERSION_KEY = {
    "embed": "model_version",
    "recluster": "algo_version",
    "name": "naming_version",
    "trend": "trend_version",
}


def _active_embed_model_version() -> str | None:
    """Đọc `model_version` hiện hành từ `configs/clustering.yaml` (đọc một lần, lỗi → None)."""
    global _CLUSTERING_MV_CACHE
    if _CLUSTERING_MV_CACHE is not None:
        return _CLUSTERING_MV_CACHE or None
    try:
        cfg = yaml.safe_load(_CLUSTERING_CFG.read_text("utf-8")) or {}
        mv = cfg.get("model_version")
        _CLUSTERING_MV_CACHE = str(mv).strip() if mv else ""
    except (OSError, yaml.YAMLError):
        _CLUSTERING_MV_CACHE = ""
    return _CLUSTERING_MV_CACHE or None


def _fmt_vi(n: Any) -> str:
    return f"{int(n):,}".replace(",", ".")


def _step_summary(step: str, raw_status: str | None, st: dict[str, Any]) -> str | None:
    if raw_status == "running":
        done, total = st.get("done"), st.get("total")
        if isinstance(done, int) and isinstance(total, int) and total > 0:
            unit = "bài" if step == "embed" else ("cụm" if step == "name" else "")
            return f"{_fmt_vi(done)}/{_fmt_vi(total)}{' ' + unit if unit else ''}"
        return "Đang xử lý…"
    if raw_status != "ok":
        return None
    if step == "embed":
        return f"{_fmt_vi(st['n_articles'])} bài" if st.get("n_articles") is not None else None
    if step == "recluster":
        parts = []
        if st.get("n_new_events") is not None:
            parts.append(f"{_fmt_vi(st['n_new_events'])} sự kiện mới")
        if st.get("n_moved"):
            parts.append(f"{_fmt_vi(st['n_moved'])} đổi cụm")
        if st.get("n_merged"):
            parts.append(f"{_fmt_vi(st['n_merged'])} gộp")
        if not parts and st.get("n_window") is not None:
            parts.append(f"{_fmt_vi(st['n_window'])} bài")
        return " · ".join(parts) if parts else None
    if step == "name":
        parts = []
        if st.get("n_named") is not None:
            parts.append(f"{_fmt_vi(st['n_named'])} tên")
        if st.get("n_generated"):
            parts.append(f"{_fmt_vi(st['n_generated'])} ViT5 sinh")
        return " · ".join(parts) if parts else None
    if step == "trend":
        parts = []
        if st.get("n_rows") is not None:
            parts.append(f"{_fmt_vi(st['n_rows'])} dòng")
        if st.get("n_events") is not None:
            parts.append(f"{_fmt_vi(st['n_events'])} sự kiện")
        return " · ".join(parts) if parts else None
    return None


def _build_worker_steps(step_rows: list[dict[str, Any]], alive: bool) -> list[dict[str, Any]]:
    by_step = {r["step"]: r for r in step_rows if r.get("step") in EVENT_STEPS}
    out: list[dict[str, Any]] = []
    for step in EVENT_STEPS:
        sr = by_step.get(step)
        if sr is None:
            out.append({
                "step": step, "status": "off", "running": False, "version": None,
                "done": None, "total": None, "pct": None, "seconds": None,
                "started_at": None, "finished_at": None, "summary": None, "error": None,
            })
            continue
        raw_status = sr.get("status")
        st = sr.get("stats") if isinstance(sr.get("stats"), dict) else {}
        ver = sr.get("versions") if isinstance(sr.get("versions"), dict) else {}
        is_running = raw_status == "running" and alive
        if raw_status == "failed":
            s_status: FlowStatus = "bad"
        elif is_running:
            s_status = "ok"
        elif raw_status == "running":
            s_status = "warn"
        elif raw_status == "ok":
            s_status = "ok"
        else:
            s_status = "off"
        done = st.get("done") if isinstance(st.get("done"), int) else None
        total = st.get("total") if isinstance(st.get("total"), int) else None
        if raw_status == "running":
            pct = round(min(100.0, max(0.0, done * 100.0 / total)), 1) if (
                done is not None and total is not None and total > 0
            ) else None
        elif raw_status == "ok":
            pct = 100.0
        else:
            pct = None
        if raw_status == "ok" and st.get("seconds") is not None:
            sec: float | None = round(max(0.0, float(st["seconds"])), 2)
        elif sr.get("seconds") is not None:
            sec = round(max(0.0, float(sr["seconds"])), 2)
        else:
            sec = None
        out.append({
            "step": step,
            "status": s_status,
            "running": is_running,
            "version": ver.get(_STEP_VERSION_KEY[step]),
            "done": done if raw_status == "running" else None,
            "total": total if raw_status == "running" else None,
            "pct": pct,
            "seconds": sec,
            "started_at": sr.get("started_at"),
            "finished_at": sr.get("finished_at"),
            "summary": _step_summary(step, raw_status, st),
            "error": sr.get("error") or None,
        })
    return out


_FLOW_SQL = """
    SELECT
        now() AS generated_at,
        (SELECT count(*) FROM articles) AS articles,
        (SELECT count(*) FROM articles WHERE crawled_at >= now() - interval '1 hour') AS new_1h,
        (SELECT max(crawled_at) FROM articles) AS last_crawled,
        (SELECT count(*) FROM events WHERE status = 'open') AS events_open,
        (SELECT count(*) FROM article_ner) AS rag_articles,
        (SELECT count(*) FROM rag_chunks) AS rag_chunks,
        (SELECT count(*) FROM articles a
         LEFT JOIN article_embeddings e
           ON e.article_id = a.article_id AND e.model_version = %s AND e.content_hash = a.content_hash
         WHERE e.article_id IS NULL AND a.published_at >= now() - interval '7 days') AS pending_embed,
        EXISTS (
            SELECT 1 FROM pg_locks l JOIN pg_database d ON d.oid = l.database
            WHERE l.locktype = 'advisory' AND d.datname = current_database() AND l.granted
              AND l.classid = %s AND l.objid = %s AND l.objsubid = 1
        ) AS worker_alive,
        ew.step AS w_step,
        ew.status AS w_status,
        coalesce(ew.finished_at, ew.started_at) AS w_at,
        left(ew.error, 300) AS w_error,
        rs.status AS rag_last_status,
        coalesce(rs.finished_at, rs.started_at) AS rag_last_at
    FROM (SELECT 1) _one
    LEFT JOIN LATERAL (
        SELECT step, status, started_at, finished_at, error
        FROM worker_runs
        WHERE step = ANY(%s)
        ORDER BY started_at DESC, run_id DESC
        LIMIT 1
    ) ew ON true
    LEFT JOIN LATERAL (
        SELECT status, started_at, finished_at
        FROM worker_runs
        WHERE step = 'rag_sync'
        ORDER BY started_at DESC, run_id DESC
        LIMIT 1
    ) rs ON true
"""

_FLOW_STEPS_SQL = """
    SELECT DISTINCT ON (step)
        step, status, started_at, finished_at, stats, versions, left(error, 300) AS error,
        extract(epoch FROM coalesce(finished_at, now()) - started_at)::float8 AS seconds
    FROM worker_runs
    WHERE step = ANY(%s)
    ORDER BY step, started_at DESC, run_id DESC
"""


def live_flow(
    conn: psycopg.Connection,
    crawler: dict[str, Any] | None,
    rag: dict[str, Any],
    api_info: dict[str, Any],
    host: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Ảnh chụp nhanh (< 100 ms) tình trạng 5 chặng chính cho trang Luồng hệ thống."""
    mv = _active_embed_model_version() or ""
    row = _rows(conn, _FLOW_SQL, (mv, WORKER_LOCK >> 32, WORKER_LOCK & 0xFFFFFFFF, list(EVENT_STEPS)))[0]
    step_rows = _rows(conn, _FLOW_STEPS_SQL, (list(EVENT_STEPS),))

    articles = int(row["articles"] or 0)
    rag_articles = int(row["rag_articles"] or 0)
    rag_chunks = int(row["rag_chunks"] or 0)
    pending_articles = max(0, articles - rag_articles)
    pending_embed = int(row.get("pending_embed") or 0)

    # 1. Crawler
    if crawler is None:
        c_status: FlowStatus = "off"
        crawler_block: dict[str, Any] = {
            "status": c_status, "reachable": False, "stale": False, "enabled": False,
            "active_job_id": None, "interval_minutes": None, "next_run_at": None, "sources": [],
        }
    else:
        stale = bool(crawler.get("stale"))
        enabled = bool(crawler.get("enabled"))
        jobs = crawler.get("jobs") or []
        latest_job = jobs[0] if jobs else None
        sources = list(latest_job.get("sources") or []) if isinstance(latest_job, dict) else []
        job_status = latest_job.get("status") if isinstance(latest_job, dict) else None
        bad_src = any(s.get("status") in ("failed", "blocked") or int(s.get("failed") or 0) > 0 for s in sources)
        if stale:
            c_status = "warn"
        elif job_status == "failed":
            c_status = "bad"
        elif not enabled or bad_src or job_status in ("partial", "interrupted"):
            c_status = "warn"
        else:
            c_status = "ok"
        crawler_block = {
            "status": c_status,
            "reachable": not stale,
            "stale": stale,
            "enabled": enabled,
            "active_job_id": crawler.get("active_job_id"),
            "interval_minutes": crawler.get("interval_minutes"),
            "next_run_at": crawler.get("next_run_at"),
            "sources": sources,
        }

    # 2. Postgres
    pg_status: FlowStatus = "ok"
    pg_block = {
        "status": pg_status,
        "articles": articles,
        "new_1h": int(row["new_1h"] or 0),
        "events_open": int(row["events_open"] or 0),
        "last_crawled": row["last_crawled"],
    }

    # 3. Worker sự kiện (kèm 4 bước chi tiết)
    alive = bool(row["worker_alive"])
    last_step = row["w_step"]
    last_status = row["w_status"]
    active_step = last_step if alive and last_status == "running" else None
    if last_status == "failed":
        w_status: FlowStatus = "bad"
    elif alive:
        w_status = "ok"
    else:
        w_status = "off"
    worker_block = {
        "status": w_status,
        "alive": alive,
        "active_step": active_step,
        "last_step": last_step,
        "last_status": last_status,
        "last_at": row["w_at"],
        "last_error": row["w_error"],
        "pending_embed": pending_embed,
        "steps": _build_worker_steps(step_rows, alive),
    }

    # 4. RAG (Qdrant + BM25 + đồng bộ)
    qdrant_ok = bool(rag.get("qdrant_ok"))
    bm25_ok = bool(rag.get("bm25_ok"))
    last_sync_status = row["rag_last_status"]
    warning: str | None = None
    if not qdrant_ok and not bm25_ok:
        r_status: FlowStatus = "bad"
        warning = "Cả Qdrant và chỉ mục BM25 đều chưa sẵn sàng."
    elif not qdrant_ok:
        r_status = "warn"
        warning = "Qdrant (:6333) không phản hồi — Hỏi đáp tạm chạy chỉ với BM25."
    elif not bm25_ok:
        r_status = "warn"
        warning = "Chưa tìm thấy chỉ mục BM25 (CURRENT.json)."
    elif last_sync_status == "failed":
        r_status = "warn"
        warning = "Lượt đồng bộ RAG gần nhất bị lỗi."
    elif pending_articles > 0:
        r_status = "warn"
        warning = f"Còn {pending_articles:,} bài chưa vào chỉ mục Hỏi đáp.".replace(",", ".")
    else:
        r_status = "ok"
    rag_block = {
        "status": r_status,
        "qdrant_ok": qdrant_ok,
        "bm25_ok": bm25_ok,
        "auto_sync_enabled": bool(rag.get("auto_sync_enabled")),
        "sync_running": bool(rag.get("sync_running")),
        "rag_articles": rag_articles,
        "rag_chunks": rag_chunks,
        "pending_articles": pending_articles,
        "last_sync_status": last_sync_status,
        "last_sync_at": row["rag_last_at"],
        "warning": warning,
    }

    # 5. API
    api_status: FlowStatus = "ok"
    api_block = {
        "status": api_status,
        "backend": str(api_info.get("backend") or "none"),
        "data_version": api_info.get("data_version"),
        "reload_seconds": api_info.get("reload_seconds"),
    }

    stages = (c_status, pg_status, w_status, r_status, api_status)
    if "bad" in stages:
        overall: FlowStatus = "bad"
    elif "warn" in stages or "off" in stages:
        overall = "warn"
    else:
        overall = "ok"

    return {
        "generated_at": row["generated_at"],
        "overall": overall,
        "crawler": crawler_block,
        "postgres": pg_block,
        "worker": worker_block,
        "rag": rag_block,
        "api": api_block,
        "host": host,
    }


def public_flow(data: dict[str, Any]) -> dict[str, Any]:
    """Bản sao `live_flow` cho khách/người không phải admin: ẩn tài nguyên máy chủ và lọc chi tiết lỗi."""
    crawler = data["crawler"]
    worker = data["worker"]
    return {
        **data,
        "host": None,
        "crawler": {
            **crawler,
            "sources": [
                {**s, "errors": [public_error(e) or "Lỗi" for e in (s.get("errors") or [])]}
                for s in (crawler.get("sources") or [])
            ],
        },
        "worker": {
            **worker,
            "last_error": public_error(worker.get("last_error")),
            "steps": [
                {**st, "error": public_error(st.get("error"))}
                for st in (worker.get("steps") or [])
            ],
        },
    }
