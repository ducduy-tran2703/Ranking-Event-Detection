"""Cambi et al.'s first-layer incremental average-cosine baseline."""

from __future__ import annotations

import numpy as np

from .base import Method


class Cambi(Method):
    key = "p4"

    def process_cycle(self, new_articles, current_time):
        self.validate_new(new_articles, current_time)
        if not new_articles:
            return

        threshold = float(self.config["assignment_threshold"])
        if not -1 <= threshold <= 1:
            raise ValueError("Cambi cosine threshold must be in [-1, 1]")

        # These scratch rows contain raw means, not re-normalized centroids.
        ids = list(self.active)
        dimension = len(self.vectors[new_articles[0].article_id])
        means = np.empty((len(ids) + len(new_articles), dimension), dtype=np.float32)
        enabled = np.ones(len(means), dtype=bool)
        row_by_id = {cluster_id: row for row, cluster_id in enumerate(ids)}
        for row, cluster in enumerate(self.active.values()):
            means[row] = cluster.vector_sum / len(cluster.members)

        for article in new_articles:
            at = article.published_at
            for cluster_id in self.expire(at):
                enabled[row_by_id[cluster_id]] = False

            article_id = article.article_id
            vector = self.vectors[article_id]
            if ids:
                scores = np.einsum("ij,j->i", means[:len(ids)], vector)
                scores[~enabled[:len(ids)]] = -np.inf
                best = int(np.argmax(scores))
                if scores[best] >= threshold:
                    cluster_id = ids[best]
                    self.assign(cluster_id, (article_id,))
                    cluster = self.active[cluster_id]
                    means[best] = cluster.vector_sum / len(cluster.members)
                    continue

            cluster_id = self.create((article_id,), at)
            row_by_id[cluster_id] = len(ids)
            means[len(ids)] = vector
            ids.append(cluster_id)
