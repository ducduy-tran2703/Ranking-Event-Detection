"""NewsLens-inspired Louvain windows with overlap tracking and event lineage."""

from __future__ import annotations

from collections import Counter, deque
from datetime import timedelta

import networkx as nx
import numpy as np

from .base import Method, cosine_neighbors, unit


class NewsLens(Method):
    key = "p2"
    state_fields = ("_window_ids", "_overlap_count")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.window = timedelta(hours=float(self.config["window_hours"]))
        self.top_k = int(self.config["top_k"])
        self.block = int(self.config["block_rows"])
        self.edge_threshold = float(self.config["edge_threshold"])
        self.minimum_size = int(self.config["minimum_community_articles"])
        self.seed = int(self.config["random_seed"])
        self.resolution = float(self.config["louvain_resolution"])
        self.min_merge_support = int(self.config["merge_min_overlap"])
        self.merge_fraction = float(self.config["merge_min_parent_fraction"])
        self.merge_share = float(self.config["merge_min_community_fraction"])
        self.merge_similarity = float(self.config["merge_centroid_threshold"])
        self.min_split_support = int(self.config["split_min_overlap"])
        self.interrupted_similarity = float(self.config["interrupted_link_threshold"])
        if self.window <= timedelta(0) or self.top_k < 1 or self.block < 1:
            raise ValueError("Invalid NewsLens window or neighbor configuration")
        if min(self.minimum_size, self.min_merge_support, self.min_split_support) < 2:
            raise ValueError("NewsLens communities, merge and split need at least two articles")
        if self.resolution <= 0 or not all(0 < value <= 1 for value in (
            self.edge_threshold, self.merge_fraction, self.merge_share,
            self.merge_similarity, self.interrupted_similarity,
        )):
            raise ValueError("Invalid NewsLens resolution or similarity configuration")
        self._window_ids: deque[str] = deque()
        self._overlap_count = 0

    def diagnostics(self) -> dict:
        return {"window_articles": len(self._window_ids), "overlap_articles": self._overlap_count}

    def _communities(self, ids: list[str]) -> list[list[str]]:
        if len(ids) < 2:
            return [[article_id] for article_id in ids]
        matrix = np.stack([self.vectors[a] for a in ids])
        graph = nx.Graph()
        graph.add_nodes_from(range(len(ids)))
        for row, neighbors, scores in cosine_neighbors(
            matrix, self.top_k, self.edge_threshold, self.block
        ):
            graph.add_weighted_edges_from(zip([row] * len(neighbors), neighbors, scores))
        if not graph.number_of_edges():
            return [[article_id] for article_id in ids]
        groups = nx.community.louvain_communities(
            graph, weight="weight", resolution=self.resolution, seed=self.seed
        )
        return [[ids[row] for row in sorted(part)] for part in sorted(groups, key=min)]

    def _interrupted_link(self, new_ids, old_ids, centers, claimed):
        if not old_ids:
            return None
        first = self.articles[new_ids[0]].published_at
        center = unit(np.sum([self.vectors[a] for a in new_ids], axis=0))
        similarities = np.einsum("ij,j->i", centers, center)
        for row in np.argsort(-similarities, kind="stable"):
            if similarities[row] < self.interrupted_similarity:
                break
            cluster_id = old_ids[row]
            cluster = self.active.get(cluster_id)
            if cluster and cluster_id not in claimed and cluster.last_published_at < first:
                return cluster_id
        return None

    def _strong_merger(self, row, known, visible, primary, centers):
        total = sum(known.values())
        eligible = [
            parent for parent, count in known.items()
            if parent in self.active and primary[parent] == row
            and count >= self.min_merge_support
            and count / visible[parent] >= self.merge_fraction
            and count / total >= self.merge_share
        ]
        eligible.sort(key=lambda parent: (-known[parent], parent))
        if len(eligible) < 2:
            return []
        winner = eligible[0]
        donors = [
            parent for parent in eligible[1:]
            if float(centers[winner] @ centers[parent]) >= self.merge_similarity
        ]
        return [winner, *donors] if donors else []

    def process_cycle(self, new_articles, current_time):
        self.validate_new(new_articles, current_time)
        self.expire(current_time)
        cutoff = current_time - self.window
        while self._window_ids and self.articles[self._window_ids[0]].published_at < cutoff:
            self._window_ids.popleft()
        self._overlap_count = len(self._window_ids)
        for article in new_articles:
            self.mark_unassigned(article.article_id, "noise", current_time)
            if article.published_at >= cutoff:
                self._window_ids.append(article.article_id)
        self.expire(current_time)
        if not new_articles:
            return

        ids = [
            a for a in self._window_ids
            if a in self.waiting or self.assignments.get(a) in self.active
        ]
        groups = self._communities(ids)
        memberships = {a: self.assignments[a] for a in ids if a in self.assignments}
        visible = Counter(memberships.values())
        votes = [Counter(memberships[a] for a in group if a in memberships) for group in groups]
        majority = [
            next((p for p, n in counts.items() if n * 2 > sum(counts.values())), None)
            for counts in votes
        ]

        # A parent keeps its ID on the largest child that predominantly links to
        # it. A conservative merge also requires each donor to prefer this group.
        primary = {}
        for row in sorted(range(len(groups)), key=lambda i: (-len(groups[i]), i)):
            for parent in votes[row]:
                primary.setdefault(parent, row)
        for row in sorted(range(len(groups)), key=lambda i: (len(groups[i]), -i)):
            if majority[row] is not None:
                primary[majority[row]] = row

        old_ids = list(self.active)
        normals = {p: unit(self.active[p].vector_sum) for p in old_ids}
        centers = np.stack(list(normals.values())) if old_ids else None
        claimed = set(primary)
        for row, group in enumerate(groups):
            new_ids = [a for a in group if a in self.waiting]
            known = votes[row]
            parent = majority[row]
            links = self._strong_merger(row, known, visible, primary, normals)
            if links:
                parent, *donors = links
                for donor in donors:
                    self.merge(donor, parent, current_time)
                self.assign(parent, new_ids)
                continue

            if parent in self.active and primary[parent] == row:
                self.assign(parent, new_ids)
                continue
            if parent in self.active and len(group) >= self.minimum_size:
                moves = [
                    a for a in group if memberships.get(a) == parent
                    and self.assignments.get(a) == parent
                ]
                if len(moves) >= self.min_split_support:
                    self.split(parent, moves, new_ids, current_time)
                    continue

            if len(new_ids) >= self.minimum_size:
                target = (
                    self._interrupted_link(new_ids, old_ids, centers, claimed)
                    if not known else None
                )
                if target:
                    self.assign(target, new_ids)
                    claimed.add(target)
                else:
                    self.create(new_ids, current_time)
                continue
            for article_id in new_ids:
                self.mark_unassigned(article_id, "noise", current_time)
