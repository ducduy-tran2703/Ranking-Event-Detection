"""USTORY-inspired confidence, novel seeds and rolling story summaries."""

from __future__ import annotations

import heapq
from datetime import timedelta

import numpy as np

from .base import Method, cosine_neighbors, unit


class UStory(Method):
    key = "p1"
    state_fields = ("_story_sums", "_contributions")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.window = timedelta(hours=float(self.config["window_hours"]))
        self.minimum_seed = int(self.config["minimum_seed_articles"])
        self.assign_threshold = float(self.config["assignment_threshold"])
        self.margin = float(self.config["confidence_margin"])
        self.seed_threshold = float(self.config["seed_threshold"])
        self.novelty_threshold = float(self.config["seed_novelty_threshold"])
        self.top_k = int(self.config["seed_top_k"])
        self.block = int(self.config["block_rows"])
        if not timedelta(0) < self.window <= timedelta(days=7):
            raise ValueError("USTORY window must be in (0, 168] hours")
        if self.minimum_seed < 2 or self.top_k < 1 or self.block < 1:
            raise ValueError("Invalid USTORY seed size or block configuration")
        if not all(0 <= value <= 1 for value in (
            self.assign_threshold, self.margin, self.seed_threshold, self.novelty_threshold
        )):
            raise ValueError("USTORY cosine thresholds and margin must be in [0, 1]")
        self._story_sums: dict[str, np.ndarray] = {}
        self._contributions: list[tuple[float, str, str]] = []

    def _add_story_vectors(self, cluster_id: str, article_ids: list[str]) -> None:
        if cluster_id not in self._story_sums:
            self._story_sums[cluster_id] = np.zeros_like(self.vectors[article_ids[0]])
        accumulator = self._story_sums[cluster_id]
        for article_id in article_ids:
            accumulator += self.vectors[article_id]
            stamp = self.articles[article_id].published_at.timestamp()
            heapq.heappush(self._contributions, (stamp, article_id, cluster_id))

    def _trim_story_summaries(self, cutoff) -> None:
        cutoff_stamp = cutoff.timestamp()
        while self._contributions and self._contributions[0][0] < cutoff_stamp:
            _, article_id, cluster_id = heapq.heappop(self._contributions)
            if cluster_id in self._story_sums:
                self._story_sums[cluster_id] -= self.vectors[article_id]
        for cluster_id in list(self._story_sums):
            if cluster_id not in self.active or self.active[cluster_id].last_published_at < cutoff:
                del self._story_sums[cluster_id]

    def _match_existing(self, pending: list[str], story_ids: list[str]) -> None:
        if not pending or not story_ids:
            return
        centers = np.stack([unit(self._story_sums[s]) for s in story_ids])
        assignments: dict[str, list[str]] = {}
        for start in range(0, len(pending), self.block):
            block_ids = pending[start:start + self.block]
            scores = np.stack([self.vectors[a] for a in block_ids]) @ centers.T
            best = np.argmax(scores, axis=1)
            rows = np.arange(len(block_ids))
            top = scores[rows, best].copy()
            accept = top >= self.assign_threshold
            if len(story_ids) >= 2:
                scores[rows, best] = -np.inf
                accept &= (top - np.max(scores, axis=1)) >= self.margin
            for row in np.flatnonzero(accept):
                cluster_id = story_ids[best[row]]
                assignments.setdefault(cluster_id, []).append(block_ids[row])
        for cluster_id, article_ids in assignments.items():
            self.assign(cluster_id, article_ids)
            self._add_story_vectors(cluster_id, article_ids)

    def _discover_seeds(self, pending: list[str], now) -> None:
        if len(pending) < self.minimum_seed:
            return
        vectors = np.stack([self.vectors[a] for a in pending])
        graph = [{row} for row in range(len(vectors))]
        for row, neighbors, _ in cosine_neighbors(
            vectors, self.top_k, self.seed_threshold, self.block
        ):
            for neighbor in neighbors.tolist():
                graph[row].add(neighbor)
                graph[neighbor].add(row)

        # Pick dense local seeds deterministically, then verify their coherence
        # against their own mean to avoid simple single-link chaining.
        used = np.zeros(len(vectors), dtype=bool)
        for row in sorted(range(len(graph)), key=lambda i: (-len(graph[i]), i)):
            if used[row]:
                continue
            candidates = np.array(sorted(i for i in graph[row] if not used[i]))
            if len(candidates) < self.minimum_seed:
                continue
            center = unit(vectors[candidates].sum(axis=0))
            members = candidates[(vectors[candidates] @ center) >= self.seed_threshold]
            if len(members) < self.minimum_seed or row not in members:
                continue
            center = unit(vectors[members].sum(axis=0))
            if any(
                float(unit(total) @ center) >= self.novelty_threshold
                for total in self._story_sums.values()
            ):
                continue
            ids = [pending[i] for i in members]
            cluster_id = self.create(ids, now)
            self._add_story_vectors(cluster_id, ids)
            used[members] = True

    def process_cycle(self, new_articles, current_time):
        self.validate_new(new_articles, current_time)
        self.expire(current_time)
        cutoff = current_time - self.window
        self._trim_story_summaries(cutoff)
        for article in new_articles:
            self.mark_unassigned(article.article_id, "pending", current_time)
        self.expire(current_time)

        pending = sorted(
            (a for a in self.waiting if self.articles[a].published_at >= cutoff),
            key=self.article_key,
        )
        for article_id in pending:
            self.mark_unassigned(article_id, "pending", current_time)
        self._match_existing(pending, list(self._story_sums))
        self._discover_seeds([a for a in pending if a in self.waiting], current_time)
