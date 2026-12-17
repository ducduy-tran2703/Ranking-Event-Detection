"""DBSTREAM shared-density clustering and daily episode consolidation."""

from __future__ import annotations

import heapq
from collections import Counter, deque
from datetime import timedelta
from itertools import combinations

import networkx as nx
import numpy as np

from .base import Method, unit


class MicroClusters:
    """Dense DBSTREAM implementation of Hahsler & Bolaños, Algorithms 1–3."""

    def __init__(self, dimension: int, config: dict) -> None:
        self.radius = float(config["clustering_threshold"])
        self.fading = float(config["fading_factor"])
        self.cleanup_interval = int(config["cleanup_interval"])
        self.alpha = float(config["intersection_factor"])
        self.minimum_weight = float(config["minimum_weight"])
        self.step = 0
        self.next_id = 0
        self.ids = np.empty(32, dtype=np.int64)
        self.centers = np.empty((32, dimension), dtype=np.float32)
        self.norms_sq = np.empty(32, dtype=np.float32)
        self.weights = np.empty(32, dtype=np.float64)
        self.updated = np.empty(32, dtype=np.int64)
        self.seen_at = np.empty(32, dtype=np.float64)
        self.size = 0
        self.shared: dict[tuple[int, int], tuple[float, int]] = {}
        self.members: dict[int, deque[str]] = {}

    def _grow(self) -> None:
        for name in ("ids", "centers", "norms_sq", "weights", "updated", "seen_at"):
            values = getattr(self, name)
            grown = np.zeros((len(values) * 2, *values.shape[1:]), dtype=values.dtype)
            grown[:len(values)] = values
            setattr(self, name, grown)

    def _add(self, vector: np.ndarray, stamped: float) -> int:
        row = self.size
        if row == len(self.ids):
            self._grow()
        self.ids[row] = micro_id = self.next_id
        self.centers[row] = vector
        self.norms_sq[row] = vector @ vector
        self.weights[row] = 1
        self.updated[row] = self.step
        self.seen_at[row] = stamped
        self.members[micro_id] = deque()
        self.size += 1
        self.next_id += 1
        return micro_id

    def learn(self, vector: np.ndarray, article_id: str, at: float, cutoff: float) -> tuple[int, float]:
        n = self.size
        dots = np.einsum("ij,j->i", self.centers[:n], vector)
        distances_sq = np.maximum(self.norms_sq[:n] + vector @ vector - 2 * dots, 0)
        rows = np.flatnonzero((distances_sq < self.radius ** 2) & (self.seen_at[:n] >= cutoff))
        if len(rows):
            nearest = int(rows[np.argmin(distances_sq[rows])])
            micro_id = int(self.ids[nearest])
            old_centers = self.centers[rows].copy()
            self.weights[rows] *= np.exp2(-self.fading * (self.step - self.updated[rows]))
            self.weights[rows] += 1
            self.updated[rows] = self.step
            self.seen_at[rows] = at
            sigma = self.radius / 3
            kernel = np.exp(-distances_sq[rows] / (2 * sigma ** 2))
            proposals = old_centers + kernel[:, None] * (vector - old_centers)

            # One observation contributes once to every pair of overlapping
            # micro-clusters. Revert moves that would collapse neighboring centers.
            for i, j in combinations(range(len(rows)), 2):
                ids = (int(self.ids[rows[i]]), int(self.ids[rows[j]]))
                weight, last = self.shared.get(ids, (0.0, self.step))
                self.shared[ids] = (weight * 2 ** (-self.fading * (self.step - last)) + 1,
                                    self.step)
                delta = proposals[i] - proposals[j]
                if delta @ delta < self.radius ** 2:
                    proposals[i] = old_centers[i]
                    proposals[j] = old_centers[j]
            self.centers[rows] = proposals
            self.norms_sq[rows] = np.einsum("ij,ij->i", proposals, proposals)
            nearest_weight = float(self.weights[nearest])
        else:
            micro_id = self._add(vector, at)
            nearest_weight = 1.0
        self.members[micro_id].append(article_id)
        self.step += 1
        if self.step % self.cleanup_interval == 0:
            self._cleanup(cutoff, apply_fading=True)
        return micro_id, nearest_weight

    def _cleanup(self, cutoff: float, apply_fading: bool = False) -> bool:
        alive = self.seen_at[:self.size] >= cutoff
        weak_weight = 2 ** (-self.fading * self.cleanup_interval)
        if apply_fading:
            weights = self.weights[:self.size] * np.exp2(
                -self.fading * (self.step - self.updated[:self.size])
            )
            alive &= weights >= weak_weight
        removed = set(self.ids[:self.size][~alive].tolist())
        if removed:
            for micro_id in removed:
                del self.members[micro_id]
            for name in ("ids", "centers", "norms_sq", "weights", "updated", "seen_at"):
                values = getattr(self, name)
                retained = values[:self.size][alive]
                values[:len(retained)] = retained
            self.size -= len(removed)
        if removed or apply_fading:
            self.shared = {
                pair: (weight, stamp)
                for pair, (weight, stamp) in self.shared.items()
                if not (pair[0] in removed or pair[1] in removed)
                and (not apply_fading
                     or weight * 2 ** (-self.fading * (self.step - stamp))
                     >= self.alpha * weak_weight)
            }
        return bool(removed)

    def expire(self, cutoff, articles) -> bool:
        if not self.size:
            return False
        changed = self._cleanup(cutoff.timestamp())
        for members in self.members.values():
            while members and articles[members[0]].published_at < cutoff:
                members.popleft()
        return changed

    def components(self) -> list[list[int]]:
        # Fade centers' weights and edge weights to the *same* sample step
        # before computing relative shared density.
        reference = max(0, self.step - 1)
        weights = self.weights[:self.size] * np.exp2(
            -self.fading * (reference - self.updated[:self.size])
        )
        strong = {
            int(self.ids[row]): float(weights[row])
            for row in np.flatnonzero(weights >= self.minimum_weight)
        }
        graph = nx.Graph()
        graph.add_nodes_from(strong)
        for (a, b), (value, stamp) in self.shared.items():
            if a in strong and b in strong:
                shared_at_reference = value * 2 ** (-self.fading * (reference - stamp))
                if 2 * shared_at_reference / (strong[a] + strong[b]) >= self.alpha:
                    graph.add_edge(a, b)
        return [sorted(group) for group in sorted(nx.connected_components(graph), key=min)]


class DBStream(Method):
    key = "p3"
    state_fields = ("micro", "micro_to_macro", "micro_to_event", "_next_daily_merge")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.post_period = timedelta(hours=float(self.config["post_merge_hours"]))
        self.post_threshold = float(self.config["post_merge_threshold"])
        self.post_max_gap = timedelta(hours=float(self.config["post_merge_max_gap_hours"]))
        self.episode_threshold = float(self.config["episode_assignment_threshold"])
        self.episode_min_average = float(self.config["episode_min_average_cosine"])
        self.episode_merge_threshold = float(self.config["episode_macro_merge_threshold"])
        self.merge_min_average = float(self.config["merge_min_average_cosine"])
        self.episode_merge_min_overlap = int(self.config["episode_macro_merge_min_overlap"])
        self.episode_min_articles = int(self.config["episode_min_articles"])
        self.block = int(self.config["block_rows"])
        if self.post_period <= timedelta(0) or self.post_max_gap < timedelta(0):
            raise ValueError("Invalid DBSTREAM post-clustering timing")
        if not 0 <= self.post_threshold <= 1 or self.block < 1:
            raise ValueError("Invalid DBSTREAM post-clustering threshold or block size")
        if (
            not 0 <= self.episode_threshold <= self.episode_merge_threshold <= 1
            or not 0 <= self.episode_min_average <= 1
            or not 0 <= self.merge_min_average <= 1
            or self.episode_merge_min_overlap < 1
            or self.episode_min_articles < 1
        ):
            raise ValueError("Invalid DBSTREAM stable episode configuration")
        if (
            not 0 < float(self.config["clustering_threshold"]) <= 2
            or float(self.config["fading_factor"]) <= 0
            or int(self.config["cleanup_interval"]) < 1
            or not 0 < float(self.config["intersection_factor"]) <= 1
            or float(self.config["minimum_weight"]) <= 0
        ):
            raise ValueError("Invalid DBSTREAM density configuration")
        self.micro: MicroClusters | None = None
        self.micro_to_macro: dict[int, int] = {}
        self.micro_to_event: dict[int, str] = {}
        self._next_daily_merge = None

    def diagnostics(self) -> dict:
        return {
            "sample_step": self.micro.step if self.micro else 0,
            "micro_clusters": self.micro.size if self.micro else 0,
            "macro_clusters": len(set(self.micro_to_macro.values())),
            "shared_density_edges": len(self.micro.shared) if self.micro else 0,
            "mapped_micro_clusters": len(self.micro_to_event),
        }

    def process_cycle(self, new_articles, current_time):
        self.validate_new(new_articles, current_time)
        for article in new_articles:
            at = article.published_at
            self.expire(at)
            vector = self.vectors[article.article_id]
            if self.micro is None:
                self.micro = MicroClusters(len(vector), self.config)
            now = at.timestamp()
            cutoff = (at - self.inactivity).timestamp()
            micro_id, weight = self.micro.learn(vector, article.article_id, now, cutoff)
            target = self.micro_to_event.get(micro_id)
            if (
                target in self.active and weight >= self.micro.minimum_weight
                and self._fits_episode(article.article_id, target)
            ):
                self.assign(target, (article.article_id,))
            else:
                self.mark_unassigned(article.article_id, "noise", current_time)

        closed = self.expire(current_time)
        if self.micro is not None:
            removed = self.micro.expire(current_time - self.inactivity, self.articles)
            if new_articles or removed or closed:
                self._project_macros(current_time)
        if self._next_daily_merge is None:
            self._next_daily_merge = current_time + self.post_period
        if current_time >= self._next_daily_merge:
            self._daily_merge(current_time)
            missed = (current_time - self._next_daily_merge) // self.post_period
            self._next_daily_merge += (missed + 1) * self.post_period

    def _project_macros(self, now) -> None:
        self.micro_to_macro = {}
        self.micro_to_event = {}
        for component in self.micro.components():
            recent = [a for i in component for a in self.micro.members[i]]
            self._resolve_episode_merges(self._active_votes(recent), now)
            candidates = self._active_votes(recent)
            # A transient shared-density bridge changes the raw macro graph,
            # but cannot by itself fuse historical episodes or overwrite the
            # route of articles carried by different micro-clusters.
            for micro_id in component:
                own = self.micro.members[micro_id]
                wait = []
                for article_id in own:
                    if article_id not in self.waiting:
                        continue
                    ordered = sorted(candidates, key=lambda c: (-candidates[c], c))
                    scored = [(self._episode_score(article_id, c), c) for c in ordered]
                    score, target = max(scored, key=lambda item: item[0], default=(0.0, None))
                    if target is not None and score >= self.episode_threshold:
                        self.assign(target, (article_id,))
                        candidates[target] += 1
                    else:
                        self.mark_unassigned(article_id, "noise", now)
                        wait.append(article_id)
                if len(wait) >= self.episode_min_articles:
                    seed = self._coherent_seed(wait)
                    if len(seed) >= self.episode_min_articles:
                        target = self.create(seed, now)
                        candidates[target] += len(seed)
                voted = self._active_votes(own)
                if voted:
                    self.micro_to_event[micro_id] = min(voted, key=lambda c: (-voted[c], c))
            self.micro_to_macro.update((i, component[0]) for i in component)

    def _active_votes(self, article_ids) -> Counter:
        return Counter(self.assignments[a] for a in article_ids
                       if self.assignments.get(a) in self.active)

    def _episode_score(self, article_id: str, cluster_id: str) -> float:
        cluster = self.active[cluster_id]
        projection = float(self.vectors[article_id] @ cluster.vector_sum)
        # Normalizing a diffuse mean makes broad episodes look more similar.
        # Reject on average member cosine before computing normalized affinity.
        if projection < self.episode_min_average * len(cluster.members):
            return -np.inf
        norm = float(np.linalg.norm(cluster.vector_sum))
        return projection / norm if norm else 0.0

    def _fits_episode(self, article_id: str, cluster_id: str) -> bool:
        return self._episode_score(article_id, cluster_id) >= self.episode_threshold

    def _coherent_seed(self, article_ids: list[str]) -> list[str]:
        ordered = sorted(article_ids, key=self.article_key)
        matrix = np.stack([self.vectors[a] for a in ordered])
        center = unit(matrix.sum(axis=0))
        keep = np.einsum("ij,j->i", matrix, center) >= self.episode_threshold
        return [a for a, accepted in zip(ordered, keep, strict=True) if accepted]

    def _resolve_episode_merges(self, candidates: Counter, now) -> None:
        eligible = sorted(
            (c for c, n in candidates.items() if n >= self.episode_merge_min_overlap),
            key=lambda c: (-candidates[c], c),
        )
        for target, source in combinations(eligible, 2):
            if target not in self.active or source not in self.active:
                continue
            if not self._merge_eligible(target, source):
                continue
            centers = unit(self.active[target].vector_sum), unit(self.active[source].vector_sum)
            if float(centers[0] @ centers[1]) >= self.episode_merge_threshold:
                self._merge_events(source, target, now)

    def _merge_events(self, source: str, target: str, now) -> None:
        self.merge(source, target, now)
        self.micro_to_event = {
            micro_id: (target if event_id == source else event_id)
            for micro_id, event_id in self.micro_to_event.items()
        }

    def _merge_eligible(self, a: str, b: str) -> bool:
        first = self.active[a]
        second = self.active[b]
        gap = max(first.first_published_at, second.first_published_at) - min(
            first.last_published_at, second.last_published_at
        )
        if gap > self.post_max_gap:
            return False
        cross_sum = float(first.vector_sum @ second.vector_sum)
        return cross_sum >= self.merge_min_average * len(first.members) * len(second.members)

    def _daily_merge(self, now) -> None:
        """Repeatedly join the closest current centers above the cosine cut."""
        ids = sorted(self.active)
        if len(ids) < 2:
            return
        normals = np.stack([unit(self.active[i].vector_sum) for i in ids])
        versions = np.zeros(len(ids), dtype=np.int64)
        queue = []

        def suggest(scores, rows, cols):
            for score, row, col in zip(scores, rows, cols, strict=True):
                a, b = int(row), int(col)
                if a > b:
                    a, b = b, a
                if ids[a] in self.active and ids[b] in self.active:
                    if self._merge_eligible(ids[a], ids[b]):
                        heapq.heappush(queue, (-float(score), a, b, versions[a], versions[b]))

        for start in range(0, len(ids), self.block):
            end = min(start + self.block, len(ids))
            scores = normals[start:end] @ normals.T
            cols = np.arange(len(ids))
            eligible = (scores >= self.post_threshold) & (cols > np.arange(start, end)[:, None])
            rows, picked = np.nonzero(eligible)
            suggest(scores[rows, picked], rows + start, picked)

        while queue:
            _, a, b, av, bv = heapq.heappop(queue)
            if (
                ids[a] not in self.active or ids[b] not in self.active
                or av != versions[a] or bv != versions[b]
            ):
                continue
            self._merge_events(ids[b], ids[a], now)
            versions[a] += 1
            normals[a] = unit(self.active[ids[a]].vector_sum)
            scores = np.einsum("ij,j->i", normals, normals[a])
            scores[a] = -np.inf
            picked = np.flatnonzero(scores >= self.post_threshold)
            suggest(scores[picked], np.full(len(picked), a), picked)
