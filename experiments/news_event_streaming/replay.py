"""Schedule each method on the same ordered stream and persist its visible snapshots."""

from __future__ import annotations

import hashlib
import json
import logging
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from time import perf_counter

from .data import Article
from .hotness import coverage
from .storage import ARTICLE_FIELDS, Writer, iso

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class Tick:
    step: int
    cycle: int | None
    at: datetime
    start: int
    stop: int
    final: bool


def schedule(articles: list[Article], init_size: int, interval: timedelta):
    if not 1 <= init_size <= len(articles):
        raise ValueError(f"Cần từ 1 đến {len(articles):,} bài để khởi tạo, đã chọn {init_size:,}")
    if interval <= timedelta(0):
        raise ValueError("Chu kỳ replay phải dương")
    start = 0
    step = 0
    previous = articles[0].published_at
    # At t0, the prefix is exclusive by index even if the next article shares its timestamp.
    for stage_end, first_cycle in ((init_size, 0), (len(articles), 1)):
        while start < stage_end:
            step += 1
            at = min(previous + interval, articles[stage_end - 1].published_at)
            stop = start
            while stop < stage_end and articles[stop].published_at <= at:
                stop += 1
            cycle = None if first_cycle == 0 and stop < stage_end else first_cycle
            yield Tick(step, cycle, at, start, stop, stop == len(articles))
            if first_cycle > 0:
                first_cycle += 1
            start, previous = stop, at


def corpus_digest(articles: list[Article]) -> str:
    digest = hashlib.sha256()
    for article in articles:
        fields = [iso(article.published_at) if key == "published_at" else getattr(article, key)
                  for key in ARTICLE_FIELDS]
        digest.update(json.dumps(fields, ensure_ascii=False, separators=(",", ":")).encode())
    return digest.hexdigest()


def _snapshot(method, tick, unassigned_counts, elapsed, warm_lineage, before, half_life):
    initial = tick.cycle == 0
    changed_clusters = method.clusters.keys() if initial else method.changed_clusters
    changed_assignments = ((method.assignments.keys() | method.unassigned.keys()) if initial
                           else method.changed_assignments)
    versions, scores, mappings = {}, {}, {}
    created, closed = [], []
    for cluster_id in sorted(changed_clusters):
        c = method.clusters[cluster_id]
        versions[cluster_id] = (method.articles[c.representative_id].title, iso(c.first_published_at),
                                iso(c.last_published_at), iso(c.closed_at), c.close_reason)
        if c.closed_at is not None:
            closed.append(cluster_id)
        if initial or cluster_id not in before:
            created.append(cluster_id)
    for cluster_id in sorted(set(method.active) | set(closed)):
        members = (method.articles[item] for item in method.clusters[cluster_id].members)
        scores[cluster_id] = coverage(members, tick.at, half_life)
    for article_id in sorted(changed_assignments):
        if article_id in method.assignments:
            mappings[article_id] = (method.assignments[article_id], "assigned", None)
        else:
            state = method.unassigned[article_id]
            mappings[article_id] = (None, state.status, iso(state.last_review_at))
    lineage = [("create", item, item) for item in created]
    lineage.extend(warm_lineage if initial else method.lineage)
    lineage.extend(("close", item, item) for item in closed)
    sizes = [scores[item]["article_count_total"] for item in method.active]
    diagnostics = method.diagnostics()
    if method.key == "p3" and (initial or tick.final or tick.cycle % 24 == 0):
        for name in ("micro_to_macro", "micro_to_event"):
            diagnostics[name] = getattr(method, name)
    summary = dict(
        cycle=tick.cycle, kind="INIT" if initial else "REPLAY", at=iso(tick.at),
        processed=tick.stop, new_articles=tick.stop if initial else tick.stop - tick.start,
        active_clusters=len(sizes), new_clusters=len(created), closed_clusters=len(closed),
        pending=unassigned_counts["pending"], noise=unassigned_counts["noise"],
        expired=unassigned_counts["expired"], merges=sum(item[0] == "merge" for item in lineage),
        splits=sum(item[0] == "split" for item in lineage), singletons=sizes.count(1),
        mean_cluster_size=sum(sizes) / len(sizes) if sizes else 0.0,
        max_cluster_size=max(sizes, default=0), elapsed_seconds=elapsed,
        diagnostics_json=json.dumps(diagnostics, ensure_ascii=False, sort_keys=True),
    )
    return summary, versions, scores, mappings, lineage


def run_replay(writer: Writer, run_id: str, method, articles: list[Article], config: dict,
               max_cycles: int | None = None) -> None:
    common = config["common"]
    every = common["checkpoint_interval"]
    interval = timedelta(hours=config["params"]["cycle_hours"])
    checkpoint = writer.load_checkpoint(run_id)
    last_cycle = writer.last_cycle(run_id)
    warm_latency = 0.0
    warm_lineage = []
    step = 0
    if checkpoint:
        method.restore_state(checkpoint["method"])
        warm_latency = checkpoint["warm_latency"]
        warm_lineage = checkpoint["warm_lineage"]
        step = checkpoint["step"]
    unassigned = {article_id: state.status for article_id, state in method.unassigned.items()}
    counts = Counter(unassigned.values())
    new_cycles = 0

    def checkpoint_for(tick: Tick) -> dict:
        return {"step": tick.step, "method": method.export_state(),
                "warm_latency": warm_latency if tick.cycle is None else 0.0,
                "warm_lineage": warm_lineage if tick.cycle is None else []}

    for tick in schedule(articles, common["init_size"], interval):
        if tick.step <= step:
            continue
        if tick.cycle is not None and tick.cycle > max(last_cycle, 0) and max_cycles == 0:
            return
        started = perf_counter()
        before = set(method.active) if tick.cycle else ()
        method.begin_cycle()
        batch = articles[tick.start:tick.stop]
        method.process_cycle(batch, tick.at)
        method.expire(tick.at)
        elapsed = perf_counter() - started
        for article in batch:
            if article.article_id not in method.assignments and article.article_id not in method.unassigned:
                raise RuntimeError(f"Thuật toán không lưu trạng thái bài {article.article_id}")
        for article_id in method.changed_assignments:
            old = unassigned.pop(article_id, None)
            if old is not None:
                counts[old] -= 1
            state = method.unassigned.get(article_id)
            if state is not None:
                unassigned[article_id] = state.status
                counts[state.status] += 1
        if tick.cycle in (None, 0):
            warm_latency += elapsed
            warm_lineage.extend(method.lineage)
        if tick.cycle is None:
            if tick.step % every == 0:
                writer.save_progress(run_id, checkpoint_for(tick), "running")
            continue
        if tick.cycle <= last_cycle:
            continue

        new_cycles += tick.cycle > 0
        pause = max_cycles is not None and new_cycles >= max_cycles
        status = "complete" if tick.final else "paused" if pause else "running"
        state = checkpoint_for(tick) if tick.cycle % every == 0 or status != "running" else None
        rows = _snapshot(method, tick, counts, warm_latency if tick.cycle == 0 else elapsed,
                         warm_lineage, before, common["half_life_hours"])
        writer.save_cycle(run_id, *rows, checkpoint=state, status=status)
        if tick.cycle == 0 or tick.cycle % 240 == 0 or status != "running":
            LOG.info("%s %s #%d %s | %d/%d bài | %d cụm active | %s", run_id, rows[0]["kind"],
                     tick.cycle, iso(tick.at), tick.stop, len(articles), len(method.active), status)
        if pause:
            return
