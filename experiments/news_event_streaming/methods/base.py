"""Shared episode state. Algorithm-specific buffers are checkpointed alongside it."""

from __future__ import annotations

import heapq
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

import numpy as np

if TYPE_CHECKING:
    from ..data import Article


@dataclass
class Cluster:
    id: str
    created_at: datetime
    first_published_at: datetime
    last_published_at: datetime
    representative_id: str
    members: set[str] = field(default_factory=set)
    vector_sum: np.ndarray | None = None
    closed_at: datetime | None = None
    close_reason: str | None = None


@dataclass(frozen=True)
class Unassigned:
    status: str
    last_review_at: datetime


class Method(ABC):
    key: str
    state_fields: tuple[str, ...] = ()

    def __init__(
        self,
        articles: Mapping[str, Article],
        vectors: Mapping[str, np.ndarray],
        config: dict,
        *,
        inactivity_days: float = 7,
    ) -> None:
        if inactivity_days <= 0:
            raise ValueError("inactivity_days must be positive")
        self.articles = articles
        self.vectors = vectors
        self.config = config
        self.inactivity = timedelta(days=inactivity_days)
        self.clusters: dict[str, Cluster] = {}
        self.active: dict[str, Cluster] = {}
        self.assignments: dict[str, str] = {}
        self.unassigned: dict[str, Unassigned] = {}
        self.waiting: set[str] = set()
        self.sequence = 0
        self._cluster_expiry: list[tuple[datetime, str]] = []
        self._unassigned_expiry: list[tuple[datetime, str]] = []
        self.begin_cycle()

    def begin_cycle(self) -> None:
        self.changed_clusters: set[str] = set()
        self.changed_assignments: set[str] = set()
        self.lineage: list[tuple[str, str, str]] = []

    @abstractmethod
    def process_cycle(self, new_articles: list[Article], current_time: datetime) -> None:
        """Consume the current batch; the replay engine schedules initialization too."""

    def get_active_clusters(self) -> Mapping[str, Cluster]:
        return self.active

    def get_pending_articles(self) -> Mapping[str, Unassigned]:
        return {
            article_id: self.unassigned[article_id]
            for article_id in sorted(self.waiting)
            if self.unassigned[article_id].status == "pending"
        }

    def get_all_cluster_metadata(self) -> Mapping[str, Cluster]:
        return self.clusters

    def export_state(self) -> dict:
        """Return the state to serialize before processing another cycle."""
        names = ("clusters", "active", "assignments", "unassigned", "waiting", "sequence")
        return {name: getattr(self, name) for name in (*names, *self.state_fields)}

    def restore_state(self, state: dict) -> None:
        for name, value in state.items():
            setattr(self, name, value)
        self._cluster_expiry = [(c.last_published_at, c.id) for c in self.active.values()]
        self._unassigned_expiry = [
            (self.articles[a].published_at, a) for a in self.waiting
        ]
        heapq.heapify(self._cluster_expiry)
        heapq.heapify(self._unassigned_expiry)
        self.begin_cycle()

    def diagnostics(self) -> dict:
        return {}

    def article_key(self, article_id: str) -> tuple[datetime, str]:
        return self.articles[article_id].published_at, article_id

    def validate_new(self, articles: list[Article], now: datetime) -> None:
        previous = None
        for article in articles:
            key = article.published_at, article.article_id
            if article.published_at > now or (previous is not None and key <= previous):
                raise ValueError("Cycle contains future, duplicate, or out-of-order articles")
            if article.article_id in self.assignments or article.article_id in self.unassigned:
                raise ValueError(f"Article has already been processed: {article.article_id}")
            previous = key

    def expire(self, now: datetime) -> list[str]:
        """The exact seven-day boundary is still eligible."""
        cutoff = now - self.inactivity
        closed = []
        while self._cluster_expiry and self._cluster_expiry[0][0] < cutoff:
            last_at, cluster_id = heapq.heappop(self._cluster_expiry)
            cluster = self.active.get(cluster_id)
            if cluster is not None and cluster.last_published_at == last_at:
                self.close(cluster_id, now, "inactive")
                closed.append(cluster_id)
        while self._unassigned_expiry and self._unassigned_expiry[0][0] < cutoff:
            _, article_id = heapq.heappop(self._unassigned_expiry)
            if article_id in self.waiting:
                self.waiting.remove(article_id)
                self.unassigned[article_id] = Unassigned(
                    "expired", self.unassigned[article_id].last_review_at
                )
                self.changed_assignments.add(article_id)
        return closed

    def close(self, cluster_id: str, now: datetime, reason: str) -> None:
        cluster = self.active.pop(cluster_id)
        cluster.closed_at = now
        cluster.close_reason = reason
        cluster.vector_sum = None
        self.changed_clusters.add(cluster_id)

    def create(self, article_ids: Iterable[str], now: datetime) -> str:
        ids = sorted(set(article_ids), key=self.article_key)
        first = self.articles[ids[0]].published_at
        self.sequence += 1
        cluster_id = f"{self.key}-{self.sequence:07d}"
        cluster = Cluster(cluster_id, now, first, first, ids[0])
        self.active[cluster_id] = self.clusters[cluster_id] = cluster
        self.assign(cluster_id, ids)
        return cluster_id

    def assign(self, cluster_id: str, article_ids: Iterable[str]) -> None:
        cluster = self.active[cluster_id]
        ids = sorted(set(article_ids) - cluster.members, key=self.article_key)
        if not ids:
            return
        if any(article_id in self.assignments for article_id in ids):
            raise ValueError("Existing assignments require an explicit merge or split")

        was_empty = not cluster.members
        addition = self.vectors[ids[0]].copy()
        for article_id in ids[1:]:
            addition += self.vectors[article_id]
        if cluster.vector_sum is None:
            cluster.vector_sum = addition
        else:
            cluster.vector_sum += addition

        first = self.article_key(ids[0])
        if first < self.article_key(cluster.representative_id):
            cluster.first_published_at, cluster.representative_id = first
        last = self.articles[ids[-1]].published_at
        if was_empty or last > cluster.last_published_at:
            cluster.last_published_at = last
            heapq.heappush(self._cluster_expiry, (last, cluster_id))

        cluster.members.update(ids)
        for article_id in ids:
            self.assignments[article_id] = cluster_id
            self.unassigned.pop(article_id, None)
            self.waiting.discard(article_id)
        self.changed_assignments.update(ids)
        self.changed_clusters.add(cluster_id)

    def mark_unassigned(self, article_id: str, status: str, now: datetime) -> None:
        previous = self.unassigned.get(article_id)
        if article_id in self.assignments or (previous is not None and previous.status == "expired"):
            return
        if previous is None:
            self.waiting.add(article_id)
            heapq.heappush(self._unassigned_expiry, self.article_key(article_id))
        self.unassigned[article_id] = Unassigned(status, now)
        self.changed_assignments.add(article_id)

    def merge(self, source_id: str, target_id: str, now: datetime) -> None:
        """Move the source members as of this cycle and preserve the prior snapshots."""
        source = self.active[source_id]
        moved = list(source.members)
        for article_id in moved:
            del self.assignments[article_id]
        self.assign(target_id, moved)
        source.members.clear()
        self.close(source_id, now, "merged")
        self.lineage.append(("merge", source_id, target_id))

    def split(self, source_id: str, moved: Iterable[str], new_ids: Iterable[str], now: datetime) -> str:
        source = self.active[source_id]
        ids = sorted(set(moved), key=self.article_key)
        if not ids or not set(ids).issubset(source.members):
            raise ValueError("A split must move members of its active parent")
        source.members.difference_update(ids)
        for article_id in ids:
            del self.assignments[article_id]
        if source.members:
            first = min(source.members, key=self.article_key)
            source.first_published_at, source.representative_id = self.article_key(first)
            source.last_published_at = max(self.article_key(a)[0] for a in source.members)
            source.vector_sum = np.sum(
                [self.vectors[a] for a in sorted(source.members)], axis=0, dtype=np.float32
            )
            heapq.heappush(self._cluster_expiry, (source.last_published_at, source_id))
            self.changed_clusters.add(source_id)
        else:
            self.close(source_id, now, "split")
        target_id = self.create((*ids, *new_ids), now)
        self.lineage.append(("split", source_id, target_id))
        return target_id


def unit(vector: np.ndarray) -> np.ndarray:
    norm = np.linalg.norm(vector)
    return vector / norm if norm else vector


def cosine_neighbors(
    matrix: np.ndarray, top_k: int, threshold: float, block_rows: int
) -> Iterable[tuple[int, np.ndarray, np.ndarray]]:
    """Yield exact window-local neighbors with bounded working memory."""
    n = len(matrix)
    k = min(top_k, n - 1)
    if k < 1:
        return
    for start in range(0, n, block_rows):
        rows = np.arange(start, min(start + block_rows, n))
        similarities = matrix[rows] @ matrix.T
        similarities[np.arange(len(rows)), rows] = -np.inf
        cols = np.argpartition(similarities, n - k, axis=1)[:, -k:]
        for row, indices, scores in zip(
            rows, cols, np.take_along_axis(similarities, cols, axis=1), strict=True
        ):
            valid = scores >= threshold
            indices, scores = indices[valid], scores[valid]
            order = np.lexsort((indices, -scores))
            yield int(row), indices[order], scores[order]
