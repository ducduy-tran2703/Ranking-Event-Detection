"""P0 — gom cụm đang chạy trên dev (src/eventrank/serving/worker.py `recluster`), bọc thành Method để so cùng khung replay.

Mỗi chu kỳ có bài mới, đúng như worker:
1. Lấy mọi bài đã thấy có giờ đăng trong [min(now − cửa sổ, bài mới sớm nhất − cửa sổ), now].
2. Gom lại TOÀN BỘ cửa sổ bằng `eventrank.clustering.pipeline.cluster` (agglo average-linkage, cắt ở `threshold`,
   cặp cách nhau > `window_hours` coi như rất xa).
3. `reconcile` của worker khớp cụm mới với sự kiện cũ (Jaccard, một-một) để giữ id; bài có thể đổi sự kiện, sự kiện bị
   rút hết bài thì đóng với lý do "merged" và ghi lineage. Bài ngoài cửa sổ giữ nguyên sự kiện.
Dùng thẳng hàm của worker/clustering (không chép lại) nên đo đúng thứ đang chạy. Mọi bài đều có sự kiện (kể cả cụm 1
bài), không có bài chờ. id sự kiện theo khung replay (`p0-0000001`), không theo dạng `E<ngày>-…` của Postgres.
"""

from __future__ import annotations

import heapq
from bisect import bisect_left, bisect_right, insort
from collections import defaultdict

import numpy as np

from eventrank.clustering.pipeline import cluster as cluster_labels
from eventrank.serving.worker import NO_LOCK, reconcile

from .base import Method


class AggloWindow(Method):
    key = "p0"
    state_fields = ("order",)

    def __init__(self, *args, **kwargs):
        self.order: list[tuple[float, str]] = []          # (giờ đăng, article_id) của mọi bài đã xử lý, tăng dần
        super().__init__(*args, **kwargs)

    def process_cycle(self, new_articles, current_time):
        self.validate_new(new_articles, current_time)
        self.expire(current_time)
        if not new_articles:
            return
        for article in new_articles:
            insort(self.order, (article.published_at.timestamp(), article.article_id))

        window = float(self.config["window_hours"]) * 3600
        now = current_time.timestamp()
        low = min(now - window, new_articles[0].published_at.timestamp() - window)
        lo, hi = bisect_left(self.order, (low, "")), bisect_right(self.order, (now, "￿"))
        ids = [aid for _, aid in self.order[lo:hi]]
        times = np.array([t for t, _ in self.order[lo:hi]])
        vectors = np.stack([self.vectors[aid] for aid in ids]).astype(np.float32)
        labels, _ = cluster_labels(vectors, times, {"algo": "agglo", "threshold": float(self.config["threshold"]),
                                                    "window_hours": float(self.config["window_hours"])})

        prev = {aid: self.assignments[aid] for aid in ids if aid in self.assignments}
        sizes = {cid: len(self.clusters[cid].members) for cid in set(prev.values())}
        plan = reconcile(ids, labels, prev, sizes, day_of=lambda _: "0",
                         lock_min_size=self.config.get("lock_min_size") or NO_LOCK, taken_ids=set(self.clusters),
                         min_lock_jaccard=float(self.config.get("min_lock_jaccard") or 0.0))
        self._apply(plan, current_time)
        missing = [a.article_id for a in new_articles if a.article_id not in self.assignments]
        if missing:
            raise AssertionError(f"reconcile bỏ sót bài mới: {missing[:3]}")

    def _apply(self, plan, now) -> None:
        by_goal: dict[str, list[str]] = defaultdict(list)
        leaving: dict[str, list[str]] = defaultdict(list)
        for aid, (goal, _) in plan.assign.items():
            by_goal[goal].append(aid)
            if aid in self.assignments:
                leaving[self.assignments[aid]].append(aid)
        for source, moved in sorted(leaving.items()):          # rút bài khỏi sự kiện cũ trước, rồi mới gán
            self._detach(source, moved)
        created = {}
        for goal in sorted(by_goal):
            if goal in plan.new_events:
                created[goal] = self.create(by_goal[goal], now)
            else:
                self.assign(goal, by_goal[goal])
        for source, goal in sorted(plan.merges.items()):
            if source in self.active and not self.active[source].members:
                self.close(source, now, "merged")
                self.lineage.append(("merge", source, created.get(goal, goal)))
        drained = [cid for cid in leaving if cid in self.active and not self.active[cid].members]
        if drained:
            raise AssertionError(f"sự kiện bị rút hết bài mà không được gộp: {drained[:3]}")

    def _detach(self, cluster_id: str, moved: list[str]) -> None:
        cluster = self.active[cluster_id]
        cluster.members.difference_update(moved)
        for aid in moved:
            del self.assignments[aid]
        self.changed_clusters.add(cluster_id)
        if cluster.members:
            first = min(cluster.members, key=self.article_key)
            cluster.first_published_at, cluster.representative_id = self.article_key(first)
            cluster.last_published_at = max(self.article_key(a)[0] for a in cluster.members)
            cluster.vector_sum = np.sum([self.vectors[a] for a in sorted(cluster.members)], axis=0, dtype=np.float32)
            heapq.heappush(self._cluster_expiry, (cluster.last_published_at, cluster_id))   # mốc cũ bị expire() bỏ qua
