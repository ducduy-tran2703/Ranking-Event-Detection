"""Worker chạy liên tục: bài mới trong Postgres → embedding → gom vào sự kiện → đặt tên → xu hướng.

    uv run --group embed --with pyvi python -m eventrank.serving.worker --once
    uv run --group embed --with pyvi python -m eventrank.serving.worker --loop     (make worker)

Mỗi vòng làm theo TRẠNG THÁI trong DB (không nhớ gì trong RAM), nên chết giữa chừng thì vòng sau làm tiếp:
- `embed`: bài trong `pending_max_age_days` chưa có vector của content_hash hiện tại (tính theo giờ đăng, hoặc theo lúc
  bài vào DB nếu lúc đó giờ đăng còn trong hạn: xem `_PENDING`).
- `recluster`: chỉ chạy khi có bài chưa thuộc sự kiện nào. Cách gom chọn bằng `worker.clustering_config`:
  - `pstar_agglo` (đang dùng, `recluster`): đánh dấu bài gần trùng báo khác (`dup_group_id`, không bỏ bài nào), gom lại mọi bài của
    7 ngày gần nhất, rồi `reconcile` khớp cụm mới với sự kiện cũ để giữ mã. Bài đã gán có thể đổi sự kiện, sự kiện có thể gộp;
    mọi lần đổi ghi vào `event_assignment_log`.
  - `pstar_sp` (`assign_stream`): xếp bài mới theo giờ đăng, gán lần lượt vào sự kiện đang mở hoặc mở sự kiện mới. Bài đã gán không đổi chỗ.
  - `agglo` (`recluster`): như `pstar_agglo` nhưng chỉ dùng embedding, không có TF-IDF, thời gian và các luật kèm theo.
- `name`: xem `_needs_name`. Bài càng mới trọng số càng lớn (naming/recent.py), nên tên đổi theo diễn biến. Thiếu mô hình thì dùng
  tiêu đề, đặt lại khi có mô hình. Tên editor không bị đổi.
- `trend`: tính lại các mốc nửa giờ gần nhất (bài có thể đến muộn hơn giờ đăng).
- Đóng sự kiện (`_closing_time`): 7 ngày không có bài mới; hoặc hệ thống vừa tắt hơn 3 ngày thì mọi sự kiện cũ đóng, bài cào bù chỉ gom với nhau.
  Tắt dưới 3 ngày thì gom tiếp như thường. Sự kiện đã đóng không nhận bài nữa.

"Bây giờ" luôn lấy từ `app_now()`: cùng code chạy được với bài thật và với phát lại (`make ingest-replay`).
Tên mô hình KHÔNG được sinh cho sự kiện giao cửa sổ tập test đặt tên (EVENTS_HIDE_NAMES_WINDOW), như `db_import`.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import logging
import os
import sys
import time
from collections import Counter
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import psycopg
import yaml
from psycopg.types.json import Jsonb

from eventrank.clustering import pipeline as clustering
from eventrank.clustering.lexical import matrix as term_matrix
from eventrank.clustering.price_series import MIXED, cluster_key, day_of, price_key
from eventrank.clustering.pstar_agglo import AggloConfig
from eventrank.clustering.pstar_agglo import cluster as cluster_star
from eventrank.clustering.pstar_sp import SpConfig, assign
from eventrank.common import db
from eventrank.embeddings.encode import encode, head_text
from eventrank.ingest import clock
from eventrank.naming import predict as naming
from eventrank.naming import recent
from eventrank.naming.dataset import _PREFIX
from eventrank.serving import store as ES
from eventrank.serving import stream_state
from eventrank.serving import worker_settings as WS
from eventrank.serving.db_import import _copy, write_embeddings
from eventrank.trending import score as trending

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3]
CONFIG = ROOT / "configs/pipeline.yaml"
WORKER_DEFAULTS = {"interval_seconds": 300, "pending_max_age_days": 7, "lock_min_size": None, "min_lock_jaccard": 0.0,
                   "rename_growth": 1.5, "rename_new_weight": 0.5,
                   "rescore_hours": 6, "backfill_hours": 48, "closed_after_hours": 48, "downtime_hours": 72}
_LOCK_KEY = 0x6576656E74776B72   # "eventwkr": chỉ một worker trên mỗi DB
HOUR = timedelta(hours=1)
NO_LOCK = 10**9                  # lock_min_size rỗng: không sự kiện nào đủ lớn để bị khoá
# Migration worker chạy được khi CHƯA áp (chỉ thêm trang cài đặt): thiếu 011 thì lịch lấy từ pipeline.yaml như cũ.
OPTIONAL_MIGRATIONS = {"011_system_settings.sql"}
SETTINGS_POLL_SECONDS = 30.0     # đang chờ vòng sau: đọc lại cài đặt event_worker mỗi chừng này giây
WORKER_STEPS = ("embed", "recluster", "name", "trend")   # các bước worker ghi worker_runs ('rag_sync' là của API)
# Bài "chờ": đăng trong hạn tính tới now, HOẶC vào DB (crawled_at) trong hạn khi giờ đăng lúc đó còn trong hạn: bài nhập
# sát mốc không bị trượt khỏi cửa sổ trước lượt worker kế tiếp (AUDIT-P1-data-03). Bài đã quá hạn lúc vào DB (nhập lịch
# sử Silver 2008–2025) vẫn bị loại. Cận dưới now - 2·hạn là hệ quả của hai điều kiện, để dùng chỉ mục published_at.
_PENDING = ("a.published_at BETWEEN %(low2)s AND %(now)s AND (a.published_at >= %(low)s "
            "OR (a.crawled_at >= %(low)s AND a.published_at >= a.crawled_at - %(age)s))")


class WorkerError(RuntimeError):
    """Không chạy được worker (cấu hình, migration, đã có worker khác). Thông báo không chứa URL DB."""


@dataclass
class WorkerConfig:
    cluster: dict[str, Any]
    naming: dict[str, Any]
    trending: dict[str, Any]
    worker: dict[str, Any] = field(default_factory=lambda: dict(WORKER_DEFAULTS))
    hide_window: tuple[datetime, datetime] | None = None

    @property
    def versions(self) -> dict[str, str]:
        return {"algo_version": self.cluster["algo_version"], "model_version": self.cluster["model_version"],
                "naming_version": self.naming["naming_version"], "trend_version": self.trending["trend_version"]}


def load_config(path: str | Path = CONFIG) -> WorkerConfig:
    with open(path, encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    cluster_cfg = ((raw.get("worker") or {}).get("clustering_config") or raw.get("clustering", {}).get("config")
                   or "configs/clustering.yaml")
    raw_window = os.environ.get("EVENTS_HIDE_NAMES_WINDOW", "")
    if raw_window.strip().lower() == ES.HIDE_OFF:
        raise WorkerError("EVENTS_HIDE_NAMES_WINDOW=off: worker không chạy khi tắt ẩn tên tập test")
    return WorkerConfig(cluster=clustering.load_config(ROOT / cluster_cfg), naming=naming.load_config(path),
                        trending=trending.load_config(path), worker={**WORKER_DEFAULTS, **(raw.get("worker") or {})},
                        hide_window=ES.parse_hide_window(raw_window))


def _pending_params(cfg: WorkerConfig, now: datetime, **extra: Any) -> dict[str, Any]:
    age = timedelta(days=cfg.worker["pending_max_age_days"])
    return {"now": now, "low": now - age, "low2": now - 2 * age, "age": age, **extra}


def fail_stale_runs(conn: psycopg.Connection) -> int:
    """Gọi khi ĐÃ giữ advisory lock (không còn worker nào khác): dòng 'running' của bước worker là của tiến trình trước
    bị giết giữa chừng (kill -9, mất điện) → 'failed', để /admin/cai-dat không báo "đang chạy" mãi."""
    return conn.execute("UPDATE worker_runs SET status = 'failed', finished_at = now(), error = 'worker khởi động lại' "
                        "WHERE status = 'running' AND step = ANY(%s)", (list(WORKER_STEPS),)).rowcount


def _conn_lost(conn: Any) -> bool:
    """Kết nối đã đóng/hỏng (Postgres khởi động lại, mạng đứt): không tự phục hồi, advisory lock cũng đã mất."""
    return bool(getattr(conn, "closed", False) or getattr(conn, "broken", False))


@contextmanager
def _step(conn: psycopg.Connection, name: str, cfg: WorkerConfig, now: datetime):
    """Một dòng `worker_runs` cho bước `name`; lỗi (cả Ctrl+C/SystemExit) được ghi lại rồi ném tiếp."""
    run_id = conn.execute("INSERT INTO worker_runs (step, app_now, versions) VALUES (%s, %s, %s) RETURNING run_id",
                          (name, now, Jsonb(cfg.versions))).fetchone()[0]
    stats: dict[str, Any] = {}
    t0 = time.perf_counter()
    try:
        yield run_id, stats
    except BaseException as e:
        try:
            conn.execute("UPDATE worker_runs SET status = 'failed', finished_at = now(), error = %s WHERE run_id = %s",
                         (f"{e.__class__.__name__}: {e}"[:2000], run_id))
        except psycopg.Error:
            if isinstance(e, Exception):
                raise
            # Ctrl+C/SystemExit: ghi không được thì vẫn ném lệnh ngắt; lần khởi động sau fail_stale_runs dọn dòng này
        raise
    stats["seconds"] = round(time.perf_counter() - t0, 2)
    conn.execute("UPDATE worker_runs SET status = 'ok', finished_at = now(), stats = %s WHERE run_id = %s",
                 (Jsonb(stats), run_id))


def _report_progress(conn: psycopg.Connection, run_id: int, done: int, total: int, **extra: Any) -> None:
    """Cập nhật tiến độ đang chạy vào `worker_runs.stats` (autocommit → API đọc thấy ngay). Lỗi DB bỏ qua."""
    try:
        conn.execute("UPDATE worker_runs SET stats = %s WHERE run_id = %s",
                     (Jsonb({"done": done, "total": total, **extra}), run_id))
    except psycopg.Error:
        pass


# ---------------------------------------------------------------------- embedding
def embed_pending(conn: psycopg.Connection, cfg: WorkerConfig, now: datetime, encoder=None,
                  logf: Callable[[str], None] = print) -> int:
    """Encode bài trong khoảng chờ chưa có vector của content_hash hiện tại (bài bị sửa thì encode lại)."""
    mv = cfg.cluster["model_version"]
    rows = conn.execute(
        "SELECT a.article_id, a.title, a.sapo FROM articles a LEFT JOIN article_embeddings e "
        "ON e.article_id = a.article_id AND e.model_version = %(mv)s AND e.content_hash = a.content_hash "
        f"WHERE e.article_id IS NULL AND {_PENDING}", _pending_params(cfg, now, mv=mv)).fetchall()
    if not rows:
        return 0
    with _step(conn, "embed", cfg, now) as (run_id, stats):
        _report_progress(conn, run_id, 0, len(rows))
        model = ROOT / cfg.cluster["model"]
        if encoder is None and not model.exists() and cfg.cluster["model"].startswith("data/"):
            raise WorkerError(f"thiếu mô hình embedding {cfg.cluster['model']}: tải theo docs/handoff/worker.md, mục Chạy")
        vec = encode({aid: head_text(clustering._clean(t), clustering._clean(s)) for aid, t, s in rows},
                     str(model) if model.exists() else cfg.cluster["model"], cfg.cluster["prep"],
                     chunk=64, encoder=encoder, log=logf,
                     on_progress=lambda d, t: _report_progress(conn, run_id, d, t))
        stats["n_articles"] = write_embeddings(conn, mv, vec)
    return len(rows)


# ---------------------------------------------------------------------- đối chiếu event_id
@dataclass
class Plan:
    assign: dict[str, tuple[str, str]] = field(default_factory=dict)  # article_id → (event_id mới, lý do)
    new_events: dict[str, str] = field(default_factory=dict)          # event_id mới → article_id bài đầu
    merges: dict[str, str] = field(default_factory=dict)              # sự kiện bị gộp → sự kiện nhận


def _new_id(members: list[str], day_of: Callable[[str], str], taken: set[str]) -> tuple[str, str]:
    """E<ngày bài đầu>-<8 ký tự article_id>; trùng id đã có (kể cả sự kiện đã gộp) thì thử bài tiếp theo của cụm, hết bài
    thì băm article_id kèm số đếm: vẫn đúng định dạng và xác định được từ dữ liệu."""
    for aid in members:
        eid = f"E{day_of(aid)}-{aid[:8]}"
        if eid not in taken:
            return eid, aid
    first = members[0]
    for n in itertools.count(1):
        eid = f"E{day_of(first)}-{hashlib.sha256(f'{first}:{n}'.encode()).hexdigest()[:8]}"
        if eid not in taken:
            return eid, first
    raise AssertionError("unreachable")


def reconcile(ids: list[str], labels: Iterable[int], prev: dict[str, str], sizes: dict[str, int],
              day_of: Callable[[str], str], lock_min_size: int = 3, taken_ids: Iterable[str] = (),
              min_lock_jaccard: float = 0.0) -> Plan:
    """Khớp cụm mới với sự kiện cũ. `ids` theo thứ tự thời gian; `prev`: article_id → event_id hiện tại (bài trong cửa
    sổ); `sizes`: event_id → tổng số bài (kể cả bài ngoài cửa sổ).

    - Sự kiện ≥ `lock_min_size` bài bị KHOÁ: chỉ lớn thêm, bài của nó không bị chuyển đi (trừ khi cả sự kiện bị gộp).
    - Cụm trùng sự kiện khoá với Jaccard ≥ `min_lock_jaccard` → nhận sự kiện khoá trùng nhiều bài nhất. Chỉ chạm vài bài
      thì KHÔNG nhập: bài đã khoá ở lại sự kiện của nó, phần còn lại xét như cụm thường. Cụm còn lại khớp sự kiện nhỏ
      theo Jaccard lớn nhất, một-một. Không khớp được → sự kiện mới.
    - Một sự kiện khoá khác nằm TRỌN trong cụm → gộp vào sự kiện được chọn (status = merged, không xoá).
    - Sự kiện nhỏ bị rút hết bài → đánh dấu gộp vào nơi nhận nhiều bài của nó nhất.
    """
    clusters: dict[int, list[str]] = {}
    for aid, lab in zip(ids, labels, strict=True):
        clusters.setdefault(int(lab), []).append(aid)
    in_window = Counter(prev.values())
    locked = {e for e in in_window if sizes[e] >= lock_min_size}
    target: dict[int, str] = {}
    overlaps: dict[int, Counter] = {}
    pairs = []
    for c, members in clusters.items():
        count = Counter(prev[a] for a in members if a in prev)
        overlaps[c] = count
        jaccard = {e: n / (len(members) + in_window[e] - n) for e, n in count.items()}
        hit = [e for e in count if e in locked and jaccard[e] >= min_lock_jaccard]
        if hit:
            target[c] = min(hit, key=lambda e: (-count[e], -sizes[e], e))
            continue
        pairs += [(-jaccard[e], -len(members), members[0], c, e) for e in count if e not in locked]
    used: set[str] = set()
    for _, _, _, c, e in sorted(pairs):                       # Jaccard giảm dần; hoà → cụm lớn hơn, cụm sớm hơn
        if c not in target and e not in used:
            target[c] = e
            used.add(e)

    plan = Plan()
    taken = set(taken_ids) | set(sizes)
    for c in sorted(clusters, key=lambda c: clusters[c][0]):
        movable = [a for a in clusters[c] if prev.get(a) not in locked]
        if c not in target and movable:                       # toàn bài đã khoá → không cần sự kiện nào cả
            target[c], first = _new_id(movable, day_of, taken)
            taken.add(target[c])
            plan.new_events[target[c]] = first
    for c, members in clusters.items():
        goal = target.get(c)
        if goal is None:
            continue
        for e in overlaps[c]:
            if e in locked and e != goal and sizes[e] == overlaps[c][e]:
                plan.merges[e] = goal
        for a in members:
            old = prev.get(a)
            if old == goal:
                continue
            if old in plan.merges:
                plan.assign[a] = (goal, "merge")
            elif old not in locked:
                plan.assign[a] = (goal, "recluster")

    goals = set(target.values())
    moved_out = Counter(prev[a] for a, _ in ((a, g) for a, g in plan.assign.items()) if a in prev)
    for e, n in in_window.items():
        if e in goals or e in plan.merges or n != sizes[e] or moved_out[e] != n:
            continue
        where = Counter(plan.assign[a][0] for a in prev if prev[a] == e)
        plan.merges[e] = min(where, key=lambda g: (-where[g], g))
    return plan


def _vn_day(ts: datetime) -> str:
    return ts.astimezone(ES.VN).strftime("%Y%m%d")


def recluster(conn: psycopg.Connection, cfg: WorkerConfig, now: datetime, logf: Callable[[str], None] = print) -> int:
    """Gom lại mọi bài trong cửa sổ quanh bài mới (`pstar_agglo`, `agglo`) rồi khớp với sự kiện cũ (`reconcile`). Trả số bài mới đã gán.
    Không có bài chờ → không làm gì (sự kiện cũ không bị xáo trộn vô cớ)."""
    cc, mv = cfg.cluster, cfg.cluster["model_version"]
    star = AggloConfig.from_config(cc) if cc["algo"] == "pstar_agglo" else None
    window = timedelta(days=star.window_days) if star else timedelta(hours=cc["window_hours"])
    new = dict(conn.execute(
        "SELECT a.article_id, a.published_at FROM articles a "
        "JOIN article_embeddings v ON v.article_id = a.article_id AND v.model_version = %(mv)s "
        "AND v.content_hash = a.content_hash LEFT JOIN event_articles ea ON ea.article_id = a.article_id "
        f"WHERE ea.article_id IS NULL AND {_PENDING}", _pending_params(cfg, now, mv=mv)).fetchall())
    if not new:
        return 0
    with _step(conn, "recluster", cfg, now) as (run_id, stats):
        low = min(now, *new.values()) - window
        rows = conn.execute(
            "SELECT a.article_id, a.published_at, v.vec, ea.event_id, a.title FROM articles a "
            "JOIN article_embeddings v ON v.article_id = a.article_id AND v.model_version = %s "
            "AND v.content_hash = a.content_hash LEFT JOIN event_articles ea ON ea.article_id = a.article_id "
            "LEFT JOIN events e ON e.event_id = ea.event_id "
            "WHERE a.published_at BETWEEN %s AND %s AND (NOT %s OR e.event_id IS NULL OR e.last_seen >= %s) "
            "ORDER BY a.published_at, a.article_id", (mv, low, now, star is not None, _closing_time(conn, cfg, now))).fetchall()
        if star:                                              # rows không có sự kiện đã đóng: bài cào bù đăng gần nó cũng không mở lại được
            labels, info = _cluster_star(conn, cfg, star, rows, new, run_id)
        else:
            labels, info = clustering.cluster(_vectors(rows), np.array([r[1].timestamp() for r in rows]), cc)
        ids, published = [r[0] for r in rows], {r[0]: r[1] for r in rows}
        prev = {r[0]: r[3] for r in rows if r[3]}
        sizes = dict(conn.execute("SELECT event_id, size FROM events WHERE event_id = ANY(%s)",
                                  (list(set(prev.values())),)).fetchall())
        # Mọi id từ ngày đầu cửa sổ trở đi (gồm id dự phòng và sự kiện đã gộp): event_id mở đầu bằng ngày YYYYMMDD.
        taken = {r[0] for r in conn.execute("SELECT event_id FROM events WHERE substring(event_id, 2, 8) >= %s",
                                            (_vn_day(low),)).fetchall()}
        plan = reconcile(ids, labels, prev, sizes, lambda aid: _vn_day(published[aid]), cfg.worker["lock_min_size"] or NO_LOCK,
                         taken, cfg.worker["min_lock_jaccard"])
        n_moved = sum(a in prev for a in plan.assign)
        with conn.transaction():
            _apply(conn, cfg, plan, prev, published, run_id, now, "recluster")
        stats.update(n_window=len(ids), n_new_articles=len(new), n_new_events=len(plan.new_events), n_moved=n_moved,
                     n_merged=len(plan.merges), **info)
    logf(f"gom lại {len(ids)} bài: {len(new)} bài mới, {len(plan.new_events)} sự kiện mới, {n_moved} bài đổi sự kiện, "
         f"gộp {len(plan.merges)} sự kiện")
    return len(new)


def _vectors(rows: list[tuple]) -> np.ndarray:
    return np.stack([np.frombuffer(r[2], dtype="<f4") for r in rows])


def _cluster_star(conn: psycopg.Connection, cfg: WorkerConfig, star: AggloConfig, rows: list[tuple], new: dict[str, datetime],
                  run_id: int) -> tuple[np.ndarray, dict[str, int]]:
    """P★-agglo (clustering/pstar_agglo.py) trên các bài của cửa sổ → (nhãn, số liệu)."""
    cc = cfg.cluster
    n_dup = stream_state.mark_near_duplicates(conn, list(new))
    times = np.array([r[1].timestamp() for r in rows])
    price = [price_key(r[4], r[1]) if cc.get("price_series") else None for r in rows]
    code: dict[str | None, int] = {}
    group = np.array([code.setdefault(k, len(code)) for k in price])
    T = None
    if star.beta:
        T = term_matrix(stream_state.tfidf_vectors(
            conn, [r[0] for r in rows], [r[1] for r in rows], cc["lexical_version"], float(cc["idf_days"]), float(cc["max_df"]),
            on_progress=lambda d, t: _report_progress(conn, run_id, d, t)))
    labels, info = cluster_star(_vectors(rows), T, times, star, group)
    return labels, {"n_near_dup": n_dup, "largest_component": info["largest_component"],
                    "n_price": sum(k is not None and r[0] in new for k, r in zip(price, rows, strict=True))}


def _stopped_at(conn: psycopg.Connection, cfg: WorkerConfig) -> datetime | None:
    """Lúc hệ thống tắt, nếu đã có lần tắt hơn `downtime_hours` giờ: giờ bài cuối cùng vào DB trước lần tắt gần nhất (tính cả lần tắt chưa
    có bài mới nào sau đó). Nhìn giờ vào DB chứ không nhìn giờ đăng: tắt 3,2 ngày rồi cào bù 3 ngày thì giờ đăng chỉ hở vài giờ. Một báo
    bị chặn không tính là tắt, vì các báo khác vẫn có bài vào. Phát lại Silver (`replay`) thì không xét: giờ vào DB là giờ thật."""
    hours = cfg.worker["downtime_hours"]
    if not hours or clock.read_clock(conn).mode != "real":
        return None
    return conn.execute("SELECT max(off) FROM (SELECT crawled_at AS off, lead(crawled_at, 1, now()) OVER (ORDER BY crawled_at) AS back "
                        "FROM articles) x WHERE back - off > %s", (timedelta(hours=hours),)).fetchone()[0]


def _closing_time(conn: psycopg.Connection, cfg: WorkerConfig, now: datetime) -> datetime:
    """Sự kiện có bài mới nhất đăng trước mốc này thì đóng: `closed_after_hours` giờ trước, hoặc lúc hệ thống tắt nếu đã tắt hơn
    `downtime_hours` giờ."""
    by_age = now - timedelta(hours=cfg.worker["closed_after_hours"])
    return max(by_age, _stopped_at(conn, cfg) or by_age)


def _price_kinds(seeds: stream_state.Seeds, new: list[tuple[str, datetime]]) -> tuple[np.ndarray, np.ndarray]:
    """(`kind`, `seed_kind`) cho `assign`: 0 = bài thường, mỗi khoá bản tin giá một số > 0, sự kiện cũ lẫn lộn = −1."""
    keys = [price_key(t, p) for t, p in [*zip(seeds.titles, seeds.published, strict=True), *new]]
    code: dict[str | None, int] = {None: 0, MIXED: -1}
    of_event: list[list[str | None]] = [[] for _ in seeds.event_ids]
    for c, k in zip(seeds.cluster.tolist(), keys, strict=False):
        of_event[c].append(k)
    number = lambda k: code.setdefault(k, len(code) - 1)
    return np.array([number(k) for k in keys]), np.array([number(cluster_key(ks)) for ks in of_event], dtype=np.int64)


def assign_stream(conn: psycopg.Connection, cfg: WorkerConfig, now: datetime, logf: Callable[[str], None] = print) -> int:
    """P★-sp (clustering/pstar_sp.py): xếp bài mới theo giờ đăng rồi gán lần lượt vào sự kiện đang mở hoặc mở sự kiện mới.
    Sự kiện trong DB là các cụm ban đầu, kể cả sự kiện do cách gom cũ tạo ra. Không bài nào đã gán bị chuyển đi."""
    cc, mv = cfg.cluster, cfg.cluster["model_version"]
    sp_cfg = SpConfig.from_config(cc)
    new = conn.execute(
        "SELECT a.article_id, a.published_at, v.vec, a.title FROM articles a "
        "JOIN article_embeddings v ON v.article_id = a.article_id AND v.model_version = %(mv)s "
        "AND v.content_hash = a.content_hash LEFT JOIN event_articles ea ON ea.article_id = a.article_id "
        f"WHERE ea.article_id IS NULL AND {_PENDING} ORDER BY a.published_at, a.article_id",
        _pending_params(cfg, now, mv=mv)).fetchall()
    if not new:
        return 0
    ids, published = [r[0] for r in new], {r[0]: r[1] for r in new}
    with _step(conn, "recluster", cfg, now) as (run_id, stats):
        n_dup = stream_state.mark_near_duplicates(conn, ids)
        E_new = np.stack([np.frombuffer(r[2], dtype="<f4") for r in new])
        reach = timedelta(days=sp_cfg.expire_days)
        off = _stopped_at(conn, cfg)
        seeds = stream_state.load_seeds(conn, mv, new[0][1] - reach, new[-1][1] + reach, E_new.shape[1])
        order, times = seeds.article_ids + ids, seeds.published + [r[1] for r in new]
        docs = [((), ())] * len(order)
        if sp_cfg.beta:
            docs = stream_state.tfidf_vectors(conn, order, times, cc["lexical_version"], float(cc["idf_days"]),
                                              float(cc["max_df"]),
                                              on_progress=lambda d, t: _report_progress(conn, run_id, d, t))
        kind, seed_kind = _price_kinds(seeds, [(r[3], r[1]) for r in new]) if cc.get("price_series") else (None, None)
        labels = assign(np.concatenate([seeds.E, E_new]), term_matrix(docs), np.array([t.timestamp() for t in times]),
                        np.concatenate([seeds.cluster, np.full(len(ids), -1)]), sp_cfg,
                        cuts=np.array([off.timestamp()] if off else []), kind=kind, seed_kind=seed_kind)[len(seeds.article_ids):]
        taken = {r[0] for r in conn.execute("SELECT event_id FROM events WHERE substring(event_id, 2, 8) >= %s",
                                            (_vn_day(new[0][1]),)).fetchall()}
        target, plan = dict(enumerate(seeds.event_ids)), Plan()
        for a, c in zip(ids, labels.tolist(), strict=True):
            if c not in target:                                      # bài mở cụm đặt tên cho event_id
                target[c], _ = _new_id([a], lambda x: _vn_day(published[x]), taken)
                taken.add(target[c])
                plan.new_events[target[c]] = a
            plan.assign[a] = (target[c], "fast")
        with conn.transaction():
            _apply(conn, cfg, plan, {}, published, run_id, now, "fast")
        stats.update(n_window=len(order), n_new_articles=len(ids), n_new_events=len(plan.new_events), n_moved=0, n_merged=0,
                     n_near_dup=n_dup,
                     n_price=int((kind[len(seeds.article_ids):] > 0).sum()) if kind is not None else 0)
    logf(f"gán {len(ids)} bài mới: {len(plan.new_events)} sự kiện mới, {len(ids) - len(plan.new_events)} bài vào sự kiện đã có, "
         f"{n_dup} bài gần trùng báo khác")
    return len(ids)


def _apply(conn: psycopg.Connection, cfg: WorkerConfig, plan: Plan, prev: dict[str, str],
           published: dict[str, datetime], run_id: int, now: datetime, method: str) -> None:
    v = cfg.versions
    titles = dict(conn.execute("SELECT article_id, title FROM articles WHERE article_id = ANY(%s)",
                               (list(plan.new_events.values()),)).fetchall())
    with conn.cursor() as cur:
        cur.executemany(
            "INSERT INTO events (event_id, first_seen, last_seen, size, n_sources, medoid_title, display_name, "
            "name_source, algo_version, model_version, trend_version) "
            "VALUES (%s, %s, %s, 1, 1, %s, %s, 'title', %s, %s, %s)",
            [(eid, published[a], published[a], titles[a], titles[a], v["algo_version"], v["model_version"],
              v["trend_version"]) for eid, a in plan.new_events.items()])
        touched = {g for g, _ in plan.assign.values()} | {prev[a] for a in plan.assign if a in prev}
        conn.execute("UPDATE event_articles SET is_medoid = false WHERE event_id = ANY(%s) AND is_medoid",
                     (list(touched),))
        cur.executemany(
            "INSERT INTO event_articles (article_id, event_id, method) VALUES (%s, %s, %s) "
            "ON CONFLICT (article_id) DO UPDATE SET event_id = EXCLUDED.event_id, method = EXCLUDED.method, "
            "assigned_at = now()", [(a, g, method) for a, (g, _) in plan.assign.items()])
        cur.executemany(
            "INSERT INTO event_assignment_log (article_id, from_event, to_event, reason, worker_run_id) "
            "VALUES (%s, %s, %s, %s, %s)", [(a, prev.get(a), g, r, run_id) for a, (g, r) in plan.assign.items()])
    _apply_merges(conn, plan.merges)
    _refresh(conn, cfg, touched - set(plan.merges), now)


def _final(merges: dict[str, str], e: str) -> str:
    seen = set()
    while e in merges and e not in seen:
        seen.add(e)
        e = merges[e]
    return e


def _apply_merges(conn: psycopg.Connection, merges: dict[str, str]) -> None:
    """Đánh dấu gộp (không xoá) và chuyển bookmark/theo dõi sang sự kiện nhận; người đã lưu cả hai thì giữ dòng cũ."""
    for loser in merges:
        winner = _final(merges, loser)
        conn.execute("UPDATE events SET merged_into = %s WHERE merged_into = %s", (winner, loser))
        conn.execute("UPDATE events SET status = 'merged', merged_into = %s, updated_at = now() WHERE event_id = %s",
                     (winner, loser))
        conn.execute("DELETE FROM trend_scores WHERE event_id = %s", (loser,))
        for table in ("event_bookmarks", "event_follows"):
            conn.execute(f"UPDATE {table} t SET event_id = %s WHERE t.event_id = %s AND NOT EXISTS "
                         f"(SELECT 1 FROM {table} o WHERE o.user_id = t.user_id AND o.event_id = %s)",
                         (winner, loser, winner))


def _refresh(conn: psycopg.Connection, cfg: WorkerConfig, event_ids: set[str], now: datetime) -> None:
    """Tính lại số liệu tổng hợp, medoid, độ tương đồng của các sự kiện vừa đổi thành viên."""
    if not event_ids:
        return
    rows = conn.execute(
        "SELECT ea.event_id, a.article_id, a.published_at, a.source, a.category, a.title, v.vec "
        "FROM event_articles ea JOIN articles a ON a.article_id = ea.article_id "
        "LEFT JOIN article_embeddings v ON v.article_id = a.article_id AND v.model_version = %s "
        "WHERE ea.event_id = ANY(%s) ORDER BY ea.event_id, a.published_at, a.article_id",
        (cfg.cluster["model_version"], list(event_ids))).fetchall()
    grouped: dict[str, list[tuple]] = {}
    for r in rows:
        grouped.setdefault(r[0], []).append(r)
    closed_after = timedelta(hours=cfg.worker["closed_after_hours"])
    events, members = [], []
    for eid, xs in grouped.items():
        with_vec = [i for i, x in enumerate(xs) if x[6] is not None]
        medoid, sims = 0, {}
        if len(with_vec) > 1:
            X = np.stack([np.frombuffer(xs[i][6], dtype="<f4") for i in with_vec])
            avg = ((X @ X.T).sum(1) - 1) / (len(with_vec) - 1)
            medoid = with_vec[int(np.argmax(avg))]            # argmax lấy chỉ số đầu → hoà thì bài sớm hơn
            sims = {with_vec[k]: float(avg[k]) for k in range(len(with_vec))}
        counts = Counter(x[3] for x in xs)
        cats = Counter(c for c in (ES.norm_category(x[4]) for x in xs) if c)
        last = xs[-1][2]
        events.append((xs[0][2], last, len(xs), len(counts), Jsonb(dict(counts)), xs[medoid][1], xs[medoid][5],
                       min(cats.items(), key=lambda kv: (-kv[1], kv[0]))[0] if cats else None,
                       "closed" if now - last > closed_after else "open", eid))
        members += [(sims.get(i), i == medoid, x[1]) for i, x in enumerate(xs)]
    with conn.cursor() as cur:
        cur.executemany(
            "UPDATE events SET first_seen = %s, last_seen = %s, size = %s, n_sources = %s, sources = %s, "
            "medoid_article_id = %s, medoid_title = %s, category_std = %s, "
            "status = CASE WHEN status IN ('open', 'closed') THEN %s ELSE status END, updated_at = now() "
            "WHERE event_id = %s", events)
        cur.executemany("UPDATE event_articles SET similarity = %s, is_medoid = %s WHERE article_id = %s", members)


# ---------------------------------------------------------------------- đặt tên
def _needs_name(conn: psycopg.Connection, cfg: WorkerConfig, retry_fallback: bool = False) -> list[str]:
    """Sự kiện cần (đặt lại) tên: chưa có tên; số bài tăng hoặc giảm từ `rename_growth` lần (gom lại có thể tách sự kiện, tên cũ đặt cho
    cả cụm lớn); các bài gán SAU lần đặt tên trước chiếm ít nhất `rename_new_weight` tổng trọng số theo độ mới (naming/recent.py) — có
    diễn biến mới; hoặc `retry_fallback` (đã có mô hình) và tên đang dùng là tên dự phòng lúc thiếu mô hình. Tên biên tập viên sửa và
    tên bị ẩn không bao giờ bị thay."""
    ids = {r[0] for r in conn.execute(
        "SELECT e.event_id FROM events e LEFT JOIN event_names n ON n.event_id = e.event_id AND n.is_current "
        "WHERE e.status IN ('open', 'closed') AND (n.event_id IS NULL OR (n.source <> 'editor' AND NOT e.name_hidden "
        "AND e.size >= 2 AND (n.size_at_naming < 2 OR e.size >= n.size_at_naming * %(g)s OR e.size * %(g)s <= n.size_at_naming "
        "OR (%(retry)s AND n.checks->>'ly_do_fallback' = %(no_model)s))))",
        {"g": cfg.worker["rename_growth"], "retry": retry_fallback, "no_model": naming.NO_MODEL})}
    if half_life := cfg.naming.get("recency_half_life_hours"):
        ids |= {r[0] for r in conn.execute(
            "SELECT event_id FROM (SELECT e.event_id, ea.assigned_at > n.created_at AS new, "
            "power(2, -extract(epoch FROM e.last_seen - a.published_at) / 3600 / %s) AS w "
            "FROM events e JOIN event_names n ON n.event_id = e.event_id AND n.is_current "
            "JOIN event_articles ea ON ea.event_id = e.event_id JOIN articles a ON a.article_id = ea.article_id "
            "WHERE e.status IN ('open', 'closed') AND n.source <> 'editor' AND NOT e.name_hidden AND e.size >= 2 "
            "AND e.updated_at > n.created_at) x GROUP BY event_id HAVING coalesce(sum(w) FILTER (WHERE new), 0) >= %s * sum(w)",
            (half_life, cfg.worker["rename_new_weight"]))}
    return sorted(ids)


def _recent_focus(articles: list[dict], times: list[datetime], vecs: list[bytes | None], nc: dict) -> list[dict]:
    """Bài đưa vào đầu vào đặt tên, chọn theo độ mới. Bài chưa có vectơ vẫn được chọn, chỉ không dẫn đầu nếu có bài có vectơ."""
    w = recent.weights(np.array([t.timestamp() for t in times]), float(nc["recency_half_life_hours"]))
    dim = next((len(v) // 4 for v in vecs if v is not None), 0)
    E = np.stack([np.zeros(dim, "<f4") if v is None else np.frombuffer(v, "<f4") for v in vecs]) if dim else None
    return recent.focus(articles, w, recent.lead(w, E), int(nc["max_titles"]), float(nc["recency_min_weight"]))


def name_events(conn: psycopg.Connection, cfg: WorkerConfig, now: datetime, generator=None,
                logf: Callable[[str], None] = print) -> int:
    use_model = generator is not None or naming.model_available(cfg.naming)
    event_ids = _needs_name(conn, cfg, retry_fallback=use_model)
    if not event_ids:
        return 0
    grouped: dict[str, list[tuple]] = {}
    for r in conn.execute(
            "SELECT ea.event_id, a.article_id, a.published_at, a.source, a.title, a.sapo, ea.is_medoid, v.vec "
            "FROM event_articles ea JOIN articles a ON a.article_id = ea.article_id "
            "LEFT JOIN article_embeddings v ON v.article_id = a.article_id AND v.model_version = %s "
            "WHERE ea.event_id = ANY(%s) ORDER BY ea.event_id, a.published_at, a.article_id",
            (cfg.cluster["model_version"], event_ids)):
        grouped.setdefault(r[0], []).append(r)
    jobs, hidden = [], []
    for eid, xs in grouped.items():
        if cfg.hide_window and xs[0][2] < cfg.hide_window[1] and xs[-1][2] >= cfg.hide_window[0]:
            hidden.append((eid, next((x[4] for x in xs if x[6]), xs[0][4]), len(xs)))
            continue
        first, last = xs[0][2].astimezone(ES.VN).isoformat(), xs[-1][2].astimezone(ES.VN).isoformat()
        articles = [{"id": x[1], "t": x[2].astimezone(ES.VN).isoformat(), "source": x[3],
                     "title": _PREFIX.sub("", clustering._clean(x[4])), "sapo": clustering._clean(x[5]),
                     "medoid": bool(x[6])} for x in xs]
        if cfg.naming.get("recency_half_life_hours") and len(xs) > 1:
            articles = _recent_focus(articles, [x[2] for x in xs], [x[7] for x in xs], cfg.naming)
        jobs.append({"event_id": eid, "size": len(xs), "n_sources": len({x[3] for x in xs}), "first_seen": first,
                     "last_seen": last, "articles": articles})
    with _step(conn, "name", cfg, now) as (run_id, stats):
        cache = naming._path(cfg.naming["cache_dir"]) / f"{cfg.naming['naming_version']}.jsonl"
        prepared = naming.prepare(jobs, cfg.naming)
        _report_progress(conn, run_id, 0, len(prepared))
        if not prepared:
            rows, info = [], {}
        elif use_model:
            rows, info = naming.name_jobs(
                prepared, cfg.naming, generator, cache, logf,
                on_progress=lambda d, t: _report_progress(conn, run_id, d, t, n_total_events=len(prepared)))
        else:                                  # thiếu mô hình không được chặn bước xu hướng phía sau
            log.warning("thiếu mô hình đặt tên %s → cụm ≥ 2 bài dùng tiêu đề bài dẫn đầu, đặt lại khi có mô hình",
                        cfg.naming["model"])
            rows, info = naming.fallback_names(prepared, cfg.naming)
        src = {j["event_id"]: naming.src_hash(j["src"]) for j in prepared}
        with conn.transaction():
            for r in rows:
                checks = {k: r[k] for k in ("ly_do_fallback", "ten_mo_hinh") if r[k]}
                _write_name(conn, r["event_id"], r["ten"], r["nguon"], cfg.naming["naming_version"], src[r["event_id"]],
                            checks, False)
            for eid, title, _ in hidden:
                _write_name(conn, eid, title, "medoid", None, None, {"an_ten": True}, True)
        stats.update(n_named=len(rows), n_hidden=len(hidden), n_generated=info.get("n_generated", 0),
                     n_fallback=info.get("n_fallback", 0))
    return len(rows) + len(hidden)


def _write_name(conn: psycopg.Connection, eid: str, name: str, source: str, version: str | None, input_hash: str | None,
                checks: dict, hidden: bool) -> None:
    conn.execute("UPDATE event_names SET is_current = false WHERE event_id = %s AND is_current", (eid,))
    conn.execute("INSERT INTO event_names (event_id, name, source, naming_version, input_hash, size_at_naming, checks) "
                 "SELECT %s, %s, %s, %s, %s, size, %s FROM events WHERE event_id = %s",
                 (eid, name, source, version, input_hash, Jsonb(checks), eid))
    conn.execute("UPDATE events SET display_name = %s, name_source = %s, name_hidden = %s, updated_at = now() "
                 "WHERE event_id = %s", (name, source, hidden, eid))


# ---------------------------------------------------------------------- xu hướng
def _floor_mark(ts: datetime, step: timedelta) -> datetime:
    """Mốc điểm gần nhất ≤ ts trên lưới `step_hours`, tính từ 0 giờ VN trong ngày."""
    day = ts.astimezone(trending.VN).replace(hour=0, minute=0, second=0, microsecond=0)
    return day + (ts - day) // step * step


def _baseline(conn: psycopg.Connection, tc: dict, now: datetime) -> list[float]:
    """Mức nền đã lưu (từ lần nạp run); DB mới chưa có → tính từ 30 ngày gần nhất và lưu lại."""
    rows = dict(conn.execute("SELECT hour_of_day, value FROM trend_baselines WHERE trend_version = %s",
                             (tc["trend_version"],)).fetchall())
    if len(rows) == 24:
        return [float(rows[h]) for h in range(24)]
    start = now - timedelta(days=30)
    ts = [r[0].timestamp() for r in conn.execute(
        "SELECT published_at FROM articles WHERE published_at >= %s AND published_at < %s", (start, now))]
    b = trending.hourly_baseline(ts, start, now)
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO trend_baselines (trend_version, hour_of_day, value, computed_from, computed_to) "
                        "VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                        [(tc["trend_version"], h, b[h], start.date(), now.date()) for h in range(24)])
    return b


def update_trend(conn: psycopg.Connection, cfg: WorkerConfig, now: datetime, changed: bool,
                 logf: Callable[[str], None] = print) -> int:
    """Tính lại các mốc trong `rescore_hours` giờ gần nhất; có khoảng hở thì bù, tối đa `backfill_hours` (phiên bản điểm chưa
    có mốc nào: bù trọn khoảng đó). Trả số mốc đã tính."""
    tc, wc, version = cfg.trending, cfg.worker, cfg.trending["trend_version"]
    step = timedelta(hours=float(tc["step_hours"]))
    end = _floor_mark(now, step)
    last = conn.execute("SELECT max(t) FROM trend_scores WHERE trend_version = %s", (version,)).fetchone()[0]
    if not changed and last is not None and last >= end:
        return 0
    oldest = end - wc["backfill_hours"] * HOUR + step
    first = max(oldest, min(end - wc["rescore_hours"] * HOUR + step, last + step)) if last is not None else oldest
    marks = []
    t = first
    while t <= end:
        marks.append(t)
        t += step
    window = timedelta(hours=trending.lookback_hours(tc))            # aging: đủ xa để điểm của sự kiện bị bỏ qua đã về dưới ngưỡng
    arts = [{"event_id": r[0], "ts": r[1].timestamp(), "source": r[2], "title": r[3], "article_id": r[4],
             "dup_group_id": r[5]} for r in conn.execute(
        "SELECT ea.event_id, a.published_at, a.source, a.title, a.article_id, a.dup_group_id FROM event_articles ea "
        "JOIN articles a ON a.article_id = ea.article_id JOIN events e ON e.event_id = ea.event_id "
        "WHERE e.status IN ('open', 'closed') AND e.last_seen >= %s", (first - window,))]
    if not arts:
        return 0
    with _step(conn, "trend", cfg, now) as (_, stats), conn.transaction():
        b = [1.0] * 24 if tc["formula"] == "aging" else _baseline(conn, tc, now)      # aging không dùng mức nền
        idx = trending.EventIndex(arts)
        scored = {m: trending.score_at(idx, m, tc, b) for m in marks}
        affected = {r[0] for r in conn.execute(
            "DELETE FROM trend_scores WHERE trend_version = %s AND t BETWEEN %s AND %s RETURNING event_id",
            (version, first, end))}
        n = _copy(conn, "trend_scores",
                  ["trend_version", "t", "event_id", "score", "rank", "n_articles", "n_articles_3h", "n_sources",
                   "n_sources_eff", "velocity"],
                  ["text", "timestamptz", "text", "float4", "int4", "int4", "int4", "int2", "float4", "float4"],
                  ((version, m, r["event_id"], r["score"], k, r["so_bai_den_t"], r["so_bai_3h"], r["so_bao"],
                    r["n_nguon_hd"], r["van_toc"]) for m, rows in scored.items() for k, r in enumerate(rows, 1)))
        affected |= {r["event_id"] for rows in scored.values() for r in rows}
        _summarize_scores(conn, version, affected, float(tc["step_hours"]), int(tc["top_n_hours"]))
        stats.update(n_marks=len(marks), n_rows=n, n_events=len(affected), config=tc)      # API đọc lưới mốc từ config
    logf(f"xu hướng: {len(marks)} mốc tới {end.isoformat()[:16]}, {n} dòng điểm")
    return len(marks)


def _summarize_scores(conn: psycopg.Connection, version: str, event_ids: set[str], step: float, top_n: int) -> None:
    ids = list(event_ids)
    conn.execute("UPDATE events SET peak_score = NULL, peak_at = NULL, total_score = NULL, top10_hours = NULL "
                 "WHERE event_id = ANY(%s)", (ids,))
    conn.execute(
        "WITH s AS (SELECT event_id, max(score) AS peak, sum(score) AS total, count(*) FILTER (WHERE rank <= %s) AS top "
        "FROM trend_scores WHERE trend_version = %s AND event_id = ANY(%s) GROUP BY event_id), "
        "p AS (SELECT DISTINCT ON (event_id) event_id, t FROM trend_scores WHERE trend_version = %s "
        "AND event_id = ANY(%s) ORDER BY event_id, score DESC, t) "
        "UPDATE events e SET peak_score = s.peak, total_score = s.total * %s, top10_hours = s.top * %s, peak_at = p.t, "
        "trend_version = %s FROM s JOIN p USING (event_id) WHERE e.event_id = s.event_id",
        (top_n, version, ids, version, ids, step, step, version))


# ---------------------------------------------------------------------- vòng lặp
def close_stale(conn: psycopg.Connection, cfg: WorkerConfig, now: datetime) -> int:
    """Đóng sự kiện có bài mới nhất đăng trước `_closing_time` và bản tin giá của những ngày trước."""
    n = 0
    if cfg.cluster.get("price_series"):
        today = now.astimezone(ES.VN).date()
        titles: dict[str, list[str | None]] = {}
        for eid, title, at in conn.execute(
                "SELECT e.event_id, a.title, a.published_at FROM events e JOIN event_articles ea ON ea.event_id = e.event_id "
                "JOIN articles a ON a.article_id = ea.article_id WHERE e.status = 'open'"):
            titles.setdefault(eid, []).append(price_key(title, at))
        past = [e for e, ks in titles.items() if (k := cluster_key(ks)) and (k == MIXED or day_of(k) < today)]
        n = conn.execute("UPDATE events SET status = 'closed', updated_at = now() WHERE event_id = ANY(%s)", (past,)).rowcount
    return n + conn.execute("UPDATE events SET status = 'closed', updated_at = now() WHERE status = 'open' AND last_seen < %s",
                            (_closing_time(conn, cfg, now),)).rowcount


def run_cycle(conn: psycopg.Connection, cfg: WorkerConfig, *, encoder=None, generator=None,
              logf: Callable[[str], None] = print) -> dict[str, int]:
    """Một vòng đầy đủ. Mọi bước tự kiểm tra có việc hay không, nên gọi lặp khi không có bài mới là rẻ."""
    now = clock.app_now(conn)
    embedded = embed_pending(conn, cfg, now, encoder, logf)
    assigned = (assign_stream if cfg.cluster["algo"] == "pstar_sp" else recluster)(conn, cfg, now, logf)
    named = name_events(conn, cfg, now, generator, logf)
    marks = update_trend(conn, cfg, now, changed=bool(assigned or named), logf=logf)
    closed = close_stale(conn, cfg, now)
    return {"embedded": embedded, "assigned": assigned, "named": named, "trend_marks": marks, "closed": closed}


def run_steps(conn: psycopg.Connection, cfg: WorkerConfig, steps: Iterable[str] | None = None, *,
              encoder=None, generator=None, logf: Callable[[str], None] = print) -> dict[str, int]:
    """Chạy chọn lọc các bước trong `WORKER_STEPS` đúng theo thứ tự chuẩn (`embed → recluster → name → trend`).

    `steps` rỗng hoặc None → chạy toàn bộ chu trình (`run_cycle`). Khi chạy chủ động bước `trend`, truyền
    `changed=True` để buộc tính lại mốc điểm mới nhất; khi có `recluster`, chạy kèm `close_stale`.
    """
    if steps is None:
        return run_cycle(conn, cfg, encoder=encoder, generator=generator, logf=logf)
    raw = [str(s).strip() for s in steps]
    if not raw:
        return run_cycle(conn, cfg, encoder=encoder, generator=generator, logf=logf)
    unknown = [s for s in raw if s not in WORKER_STEPS]
    if unknown:
        raise ValueError(f"Bước worker không hợp lệ: {', '.join(unknown)}")
    chosen = set(raw)
    now = clock.app_now(conn)
    embedded = embed_pending(conn, cfg, now, encoder, logf) if "embed" in chosen else 0
    assigned = ((assign_stream if cfg.cluster["algo"] == "pstar_sp" else recluster)(conn, cfg, now, logf)
                if "recluster" in chosen else 0)
    named = name_events(conn, cfg, now, generator, logf) if "name" in chosen else 0
    marks = update_trend(conn, cfg, now, changed=True, logf=logf) if "trend" in chosen else 0
    closed = close_stale(conn, cfg, now) if "recluster" in chosen else 0
    return {"embedded": embedded, "assigned": assigned, "named": named, "trend_marks": marks, "closed": closed}


@dataclass
class LoopSettings:
    enabled: bool
    interval: float


def current_settings(conn: psycopg.Connection, cfg: WorkerConfig, fixed_interval: float | None = None,
                     last: LoopSettings | None = None) -> LoopSettings:
    """Cài đặt `event_worker` từ DB (trang Cài đặt hệ thống); chưa có dòng/bảng → pipeline.yaml như cũ.
    `--interval` trên dòng lệnh thắng DB. Đọc DB lỗi → giữ cài đặt lần trước; kết nối đã chết → ném ra (main thoát)."""
    yaml_seconds = float(cfg.worker["interval_seconds"])
    try:
        stored = WS.load(conn, WS.default_settings(yaml_seconds))
    except psycopg.Error as e:
        if _conn_lost(conn):
            raise
        log.warning("không đọc được cài đặt event_worker (%s); giữ cài đặt cũ", e.__class__.__name__)
        return last or LoopSettings(True, fixed_interval if fixed_interval is not None else yaml_seconds)
    interval = float(stored.value.interval_seconds) if stored.from_db else yaml_seconds
    return LoopSettings(stored.value.enabled, fixed_interval if fixed_interval is not None else interval)


def _pop_trigger(conn: Any) -> WS.WorkerTrigger | None:
    """Đọc và xoá yêu cầu chạy ngay (`event_worker_trigger`); an toàn với đối tượng giả hoặc DB chưa áp 011."""
    try:
        trig = WS.load_trigger(conn)
    except AttributeError:
        return None
    except psycopg.Error as e:
        if _conn_lost(conn):
            raise
        log.warning("không đọc được yêu cầu chạy worker (%s); bỏ qua", e.__class__.__name__)
        return None
    if trig is None:
        return None
    try:
        WS.clear_trigger(conn)
    except AttributeError:
        pass
    except psycopg.Error as e:
        if _conn_lost(conn):
            raise
        log.warning("không xoá được yêu cầu chạy worker (%s)", e.__class__.__name__)
    return trig


def loop_forever(conn: psycopg.Connection, cfg: WorkerConfig, *, fixed_interval: float | None = None,
                 logf: Callable[[str], None] = print, run: Callable[..., dict[str, int]] | None = None,
                 sleep: Callable[[float], None] = time.sleep, clock: Callable[[], float] = time.monotonic,
                 max_rounds: int | None = None, poll_seconds: float = SETTINGS_POLL_SECONDS,
                 run_steps_fn: Callable[..., dict[str, int]] | None = None) -> None:
    """Vòng `--loop`: mỗi vòng đọc lại cài đặt; tắt thì bỏ vòng; trong lúc chờ đọc lại định kỳ nên đổi chu kỳ hoặc
    bấm chạy ngay trên web có hiệu lực mà không phải khởi động lại. `max_rounds` chỉ dùng cho test."""
    run = run or (lambda c, k: run_cycle(c, k, logf=logf))
    run_steps_exec = run_steps_fn or (lambda c, k, steps: run_steps(c, k, steps=steps, logf=logf))
    settings = current_settings(conn, cfg, fixed_interval)
    paused_logged = False
    pending_trigger: WS.WorkerTrigger | None = None
    rounds = 0
    while max_rounds is None or rounds < max_rounds:
        rounds += 1
        settings = current_settings(conn, cfg, fixed_interval, settings)
        trig = pending_trigger
        pending_trigger = None
        if trig is None:
            trig = _pop_trigger(conn)
        if trig is not None or settings.enabled:
            if settings.enabled:
                paused_logged = False
            try:
                if trig is not None and trig.steps:
                    logf(f"nhận lệnh chạy ngay worker ({', '.join(trig.steps)})")
                    result = run_steps_exec(conn, cfg, trig.steps)
                else:
                    if trig is not None:
                        logf("nhận lệnh chạy ngay worker (toàn bộ chu trình)")
                    result = run(conn, cfg)
                if any(result.values()):
                    logf(json.dumps(result, ensure_ascii=False))
            except (psycopg.Error, ValueError, RuntimeError, OSError) as e:
                if _conn_lost(conn):
                    raise                  # kết nối chết không tự sống lại: thoát để được khởi động lại (AUDIT-7)
                log.exception("vòng worker lỗi, thử lại sau %.0f s: %s", settings.interval, e.__class__.__name__)
        elif not paused_logged:
            logf("worker sự kiện đang TẠM DỪNG (trang Cài đặt hệ thống); vẫn đọc lại cài đặt định kỳ")
            paused_logged = True
        started = clock()
        while True:
            remaining = started + settings.interval - clock()
            if remaining <= 0:
                break
            sleep(min(poll_seconds, remaining))
            if (trig := _pop_trigger(conn)) is not None:
                pending_trigger = trig
                break                      # nhận lệnh chạy tay trên web → chạy ngay ở vòng kế (kể cả khi đang tạm dừng)
            fresh = current_settings(conn, cfg, fixed_interval, settings)
            if fresh.enabled and not settings.enabled:
                break                      # vừa bật lại → chạy luôn, không đợi hết chu kỳ cũ
            settings = fresh


def blocking_migrations(states: list[dict[str, Any]]) -> list[str]:
    """Migration phải xử lý trước khi worker chạy: chưa áp, hoặc đã áp mà file bị sửa. `missing` (đã áp, file ở nhánh khác)
    chỉ làm DB thừa bảng nên không chặn."""
    return [r["name"] for r in states if r["state"] in ("pending", "modified")
            and not (r["state"] == "pending" and r["name"] in OPTIONAL_MIGRATIONS)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eventrank.serving.worker", description=__doc__.split("\n")[0])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="chạy một vòng rồi thoát (mặc định)")
    mode.add_argument("--loop", action="store_true", help="chạy lặp")
    ap.add_argument("--steps", default=None,
                    help="các bước cần chạy, phân tách bởi dấu phẩy (embed,recluster,name,trend; chỉ dùng với --once)")
    ap.add_argument("--interval", type=float, default=None, help="giây giữa hai vòng (mặc định trong cấu hình)")
    ap.add_argument("--config", default=str(CONFIG))
    ap.add_argument("--db-env", default="DATABASE_URL", help="TÊN biến môi trường chứa URL Postgres")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logf = lambda m: print(m, flush=True)
    try:
        step_list: list[str] | None = None
        if a.steps is not None:
            if a.loop:
                raise WorkerError("tuỳ chọn --steps chỉ dùng được với --once, không dùng chung với --loop")
            step_list = [s.strip() for s in a.steps.split(",") if s.strip()]
            unknown = [s for s in step_list if s not in WORKER_STEPS]
            if unknown:
                raise WorkerError(f"bước --steps không hợp lệ: {', '.join(unknown)}")
        with db.connect(env=a.db_env) as conn:
            states = db.status(conn)
            if pending := blocking_migrations(states):
                raise WorkerError(f"migration chưa áp: {', '.join(pending)} — chạy `make db-migrate` trước")
            if extra := [r["name"] for r in states if r["state"] == "missing"]:
                logf(f"DB có migration không thuộc nhánh này (bỏ qua, không ảnh hưởng): {', '.join(extra)}")
            if any(r["state"] == "pending" for r in states):
                logf("chưa áp migration 011: lịch worker lấy từ pipeline.yaml (trang Cài đặt hệ thống chưa có hiệu lực)")
            if not conn.execute("SELECT pg_try_advisory_lock(%s)", (_LOCK_KEY,)).fetchone()[0]:
                raise WorkerError("đã có một worker khác đang chạy trên DB này")
            if n_stale := fail_stale_runs(conn):
                logf(f"đánh dấu failed {n_stale} bước worker còn 'running' từ lần chạy trước (bị ngắt giữa chừng)")
            cfg = load_config(a.config)
            if not a.loop:
                out = run_steps(conn, cfg, steps=step_list, logf=logf) if step_list else run_cycle(conn, cfg, logf=logf)
                logf(json.dumps(out, ensure_ascii=False))
                return 0
            loop_forever(conn, cfg, fixed_interval=a.interval, logf=logf, poll_seconds=3.0)
            return 0
    except (db.DatabaseConfigError, WorkerError, ES.HideWindowError) as e:
        print(f"LỖI: {e}", file=sys.stderr)
        return 1
    except psycopg.OperationalError as e:
        print(f"LỖI: mất kết nối Postgres ({e.__class__.__name__}) — worker thoát mã 2; chạy lại `make worker` khi DB "
              "sẵn sàng", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
