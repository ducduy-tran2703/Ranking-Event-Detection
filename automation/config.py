import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("baochinhphu", "nhandan", "dantri", "qdnd", "tuoitre", "thanhnien", "vietnamnet", "vnexpress")


@dataclass(frozen=True)
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(
        os.environ.get("CRAWLER_DATA_DIR", str(ROOT / "data"))).resolve())
    workers_per_source: int = 2
    timeout: float = 15
    overlap_hours: int = 24
    initial_lookback_hours: int = 24
    max_listing_pages: int = 100
    bootstrap_listing_pages: int = 3
    max_article_attempts: int = 5
    # A source that blocks or redirects us is tried once more after this wait, then left for the next slot. 0 disables it.
    block_retry_seconds: float = field(default_factory=lambda: float(
        os.environ.get("CRAWLER_BLOCK_RETRY_SECONDS", "600")))
    scheduler_enabled: bool = True
    # Pinned or resurfaced listing items older than this never enter clean_silver. 0 disables the check.
    max_article_age_days: int = field(default_factory=lambda: int(
        os.environ.get("CRAWLER_MAX_ARTICLE_AGE_DAYS", "7")))
    # After a longer stop than this, a crawl only catches up on the last `catch_up_days` days (published time).
    catch_up_days: float = field(default_factory=lambda: float(os.environ.get("CRAWLER_CATCH_UP_DAYS", "3")))
    # Off unless the service opts in, so tests and ad-hoc runs never write to a real database.
    db_sink: bool = field(default_factory=lambda: os.environ.get("CRAWLER_DB_SINK", "") == "1")
    # Minimum spacing between request STARTS, including discovery and retries.
    delays: dict = field(default_factory=lambda: {
        "baochinhphu": 2.0, "nhandan": 2.0, "dantri": 4.0, "qdnd": 2.0,
        "tuoitre": 2.0, "thanhnien": 2.0, "vietnamnet": 2.0, "vnexpress": 2.0})

    def __post_init__(self):
        if self.workers_per_source < 1 or self.max_listing_pages < 2:
            raise ValueError("workers_per_source >= 1 and max_listing_pages >= 2 required")
        if not 1 <= self.bootstrap_listing_pages <= self.max_listing_pages:
            raise ValueError("bootstrap_listing_pages must be within the page limit")
        if self.block_retry_seconds < 0:
            raise ValueError("block_retry_seconds must be nonnegative")
        if self.timeout <= 0 or self.max_article_attempts < 1:
            raise ValueError("timeout and max_article_attempts must be positive")
        if self.catch_up_days <= 0:
            raise ValueError("catch_up_days must be positive")
        if self.max_article_age_days < 0:
            raise ValueError("max_article_age_days must be nonnegative")
        if self.overlap_hours < 0 or self.initial_lookback_hours <= 0:
            raise ValueError("Invalid lookback/overlap")
        if any(self.delays.get(source, -1) < 0 for source in SOURCES):
            raise ValueError("Every source needs a nonnegative delay")
