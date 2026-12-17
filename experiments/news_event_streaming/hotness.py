"""Shared time-decayed news volume and rolling coverage statistics."""

from collections.abc import Iterable
from datetime import datetime
from math import fsum

from .data import Article


def coverage(articles: Iterable[Article], at: datetime, half_life_hours: float) -> dict:
    # A duplicate group contributes once, from its first observed publication in this event.
    ages: dict[str, float] = {}
    sources = set()
    sources_24h = set()
    sources_7d = set()
    for article in articles:
        age = (at - article.published_at).total_seconds() / 3600
        if age < 0:
            continue
        key = article.dup_group_id or article.article_id
        ages[key] = max(age, ages.get(key, age))
        sources.add(article.source)
        if age <= 24:
            sources_24h.add(article.source)
        if age <= 168:
            sources_7d.add(article.source)

    unique_ages = list(ages.values())
    volume_7d = sum(age <= 168 for age in unique_ages)
    return {
        "article_count_total": len(ages),
        "article_count_active_7d": volume_7d,
        "volume_1h": sum(age <= 1 for age in unique_ages),
        "volume_24h": sum(age <= 24 for age in unique_ages),
        "volume_7d": volume_7d,
        "unique_sources": len(sources),
        "unique_sources_24h": len(sources_24h),
        "unique_sources_7d": len(sources_7d),
        "hotness_score": fsum(2 ** (-age / half_life_hours) for age in unique_ages),
    }
