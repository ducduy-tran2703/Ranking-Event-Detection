"""Transactional SQLite snapshots. Article and cluster deltas are append-only."""

from __future__ import annotations

import csv
import io
import json
import pickle
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .data import Article
from .hotness import coverage

DEFAULT_DB = Path("outputs/news_event_streaming/replay.sqlite")

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY, method TEXT NOT NULL, dataset TEXT NOT NULL,
    status TEXT NOT NULL, created_at TEXT NOT NULL, config_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS articles (
    dataset TEXT NOT NULL, article_id TEXT NOT NULL, url TEXT, source TEXT, category TEXT,
    title TEXT, sapo TEXT, author TEXT, published_at TEXT, content_text TEXT, dup_group_id TEXT,
    PRIMARY KEY (dataset, article_id)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS cycles (
    run_id TEXT NOT NULL, cycle INTEGER NOT NULL, kind TEXT NOT NULL, at TEXT NOT NULL,
    processed INTEGER NOT NULL, new_articles INTEGER NOT NULL, active_clusters INTEGER NOT NULL,
    new_clusters INTEGER NOT NULL, closed_clusters INTEGER NOT NULL, pending INTEGER NOT NULL,
    noise INTEGER NOT NULL, expired INTEGER NOT NULL, merges INTEGER NOT NULL, splits INTEGER NOT NULL,
    singletons INTEGER NOT NULL, mean_cluster_size REAL NOT NULL, max_cluster_size INTEGER NOT NULL,
    elapsed_seconds REAL NOT NULL, diagnostics_json TEXT NOT NULL,
    PRIMARY KEY (run_id, cycle)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS cycles_time ON cycles(run_id, at, cycle);
CREATE TABLE IF NOT EXISTS cluster_versions (
    run_id TEXT NOT NULL, cluster_id TEXT NOT NULL, cycle INTEGER NOT NULL,
    representative_title TEXT NOT NULL, first_published_at TEXT, last_published_at TEXT,
    closed_at TEXT, close_reason TEXT,
    PRIMARY KEY (run_id, cluster_id, cycle)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS coverage_history (
    run_id TEXT NOT NULL, cycle INTEGER NOT NULL, cluster_id TEXT NOT NULL,
    article_count_total INTEGER NOT NULL, article_count_active_7d INTEGER NOT NULL,
    volume_1h INTEGER NOT NULL, volume_24h INTEGER NOT NULL, volume_7d INTEGER NOT NULL,
    unique_sources INTEGER NOT NULL, unique_sources_24h INTEGER NOT NULL,
    unique_sources_7d INTEGER NOT NULL, hotness_score REAL NOT NULL,
    PRIMARY KEY (run_id, cycle, cluster_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS coverage_cluster ON coverage_history(run_id, cluster_id, cycle);
CREATE TABLE IF NOT EXISTS article_history (
    run_id TEXT NOT NULL, article_id TEXT NOT NULL, cycle INTEGER NOT NULL,
    cluster_id TEXT, status TEXT NOT NULL, last_review_at TEXT,
    PRIMARY KEY (run_id, article_id, cycle)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS history_members ON article_history(run_id, cluster_id, cycle, article_id);
CREATE INDEX IF NOT EXISTS history_status ON article_history(run_id, status, cycle, article_id);
CREATE TABLE IF NOT EXISTS lineage (
    run_id TEXT NOT NULL, cycle INTEGER NOT NULL, ordinal INTEGER NOT NULL,
    kind TEXT NOT NULL, from_id TEXT NOT NULL, to_id TEXT NOT NULL,
    PRIMARY KEY (run_id, cycle, ordinal)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS checkpoints (
    run_id TEXT PRIMARY KEY, state BLOB NOT NULL
) WITHOUT ROWID;
"""

CYCLE_FIELDS = (
    "cycle", "kind", "at", "processed", "new_articles", "active_clusters", "new_clusters",
    "closed_clusters", "pending", "noise", "expired", "merges", "splits", "singletons",
    "mean_cluster_size", "max_cluster_size", "elapsed_seconds", "diagnostics_json",
)
COVERAGE_FIELDS = (
    "article_count_total", "article_count_active_7d", "volume_1h", "volume_24h", "volume_7d",
    "unique_sources", "unique_sources_24h", "unique_sources_7d", "hotness_score",
)
ARTICLE_FIELDS = (
    "article_id", "url", "source", "category", "title", "sapo", "author", "published_at",
    "content_text", "dup_group_id",
)
ARTICLE_LIST = ",".join(f"a.{name}" for name in ARTICLE_FIELDS if name != "content_text")


def iso(at: datetime | None) -> str | None:
    return at.astimezone(timezone.utc).isoformat(timespec="microseconds") if at else None


def _decay(score: float, first: str, last: str, half_life: float) -> float:
    hours = (datetime.fromisoformat(last) - datetime.fromisoformat(first)).total_seconds() / 3600
    return score * 2 ** (-hours / half_life)


class Reader:
    def __init__(self, path: Path):
        uri = Path(path).resolve().as_uri() + "?mode=ro"
        self.connection = sqlite3.connect(uri, uri=True, timeout=15)
        self._prepare_connection()

    def _prepare_connection(self) -> None:
        self.connection.row_factory = sqlite3.Row
        self.connection.create_function("fold", 1, lambda s: (s or "").casefold())
        self.connection.create_function("decay", 4, _decay)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.connection.close()

    def _rows(self, sql: str, args=()) -> list[dict]:
        return [dict(row) for row in self.connection.execute(sql, args)]

    def runs(self) -> list[dict]:
        return self._rows("SELECT * FROM runs ORDER BY created_at DESC, run_id DESC")

    def run(self, run_id: str) -> dict:
        rows = self._rows("SELECT * FROM runs WHERE run_id=?", (run_id,))
        if not rows:
            raise ValueError(f"Run không tồn tại: {run_id}")
        return rows[0]

    def cycles(self, run_id: str) -> list[dict]:
        return self._rows("SELECT * FROM cycles WHERE run_id=? ORDER BY cycle", (run_id,))

    def cycle_choices(self, run_id: str) -> list[dict]:
        return self._rows("SELECT cycle,kind,at FROM cycles WHERE run_id=? ORDER BY cycle", (run_id,))

    def cycle_info(self, run_id: str, cycle: int) -> dict:
        rows = self._rows("SELECT * FROM cycles WHERE run_id=? AND cycle=?", (run_id, cycle))
        if not rows:
            raise ValueError(f"Snapshot không tồn tại: {run_id}/{cycle}")
        return rows[0]

    def cycle_at(self, run_id: str, timestamp: str | datetime) -> dict | None:
        if isinstance(timestamp, str):
            timestamp = datetime.fromisoformat(timestamp)
        if timestamp.tzinfo is None:
            raise ValueError("Thời điểm so sánh phải có múi giờ")
        rows = self._rows(
            "SELECT * FROM cycles WHERE run_id=? AND at<=? ORDER BY at DESC, cycle DESC LIMIT 1",
            (run_id, iso(timestamp)),
        )
        return rows[0] if rows else None

    def clusters(self, run_id: str, cycle: int, status="active", limit=100, search="") -> list[dict]:
        if status not in {"active", "closed", "all"}:
            raise ValueError(f"Trạng thái cụm không hợp lệ: {status}")
        snapshot = self.cycle_info(run_id, cycle)
        run = self.run(run_id)
        half_life = json.loads(run["config_json"])["common"]["half_life_hours"]
        # Active groups already have coverage at this tick. Only query historic state for closed groups.
        active = """
            SELECT v.*, 'active' status, h.article_count_total, h.article_count_active_7d,
                   h.volume_1h,h.volume_24h,h.volume_7d,h.unique_sources,h.unique_sources_24h,
                   h.unique_sources_7d,h.hotness_score
            FROM coverage_history h JOIN cluster_versions v USING (run_id, cluster_id)
            WHERE h.run_id=:run AND h.cycle=:cycle AND v.closed_at IS NULL AND v.cycle=(
                SELECT max(x.cycle) FROM cluster_versions x
                WHERE x.run_id=h.run_id AND x.cluster_id=h.cluster_id AND x.cycle<=:cycle
            )"""
        closed = """
            SELECT v.*, 'closed' status, h.article_count_total, 0 article_count_active_7d,
                   0 volume_1h,0 volume_24h,0 volume_7d,h.unique_sources,0 unique_sources_24h,
                   0 unique_sources_7d,decay(h.hotness_score,c.at,:at,:half_life) hotness_score
            FROM cluster_versions v
            JOIN coverage_history h USING(run_id,cluster_id,cycle)
            JOIN cycles c USING(run_id,cycle)
            WHERE v.run_id=:run AND v.closed_at IS NOT NULL AND v.cycle<=:cycle"""
        selected = {"active": active, "closed": closed, "all": active + " UNION ALL " + closed}
        sql = f"""
            WITH groups AS ({selected[status]})
            SELECT g.*, row_number() OVER(ORDER BY g.hotness_score DESC,g.cluster_id) rank
            FROM groups g
            WHERE (:search='' OR instr(fold(g.representative_title),:search)>0 OR EXISTS (
                SELECT 1 FROM article_history m JOIN articles a ON a.dataset=:dataset
                    AND a.article_id=m.article_id
                WHERE m.run_id=:run AND m.cluster_id=g.cluster_id AND m.cycle<=:cycle
                  AND m.cycle=(SELECT max(x.cycle) FROM article_history x
                      WHERE x.run_id=:run AND x.article_id=m.article_id AND x.cycle<=:cycle)
                  AND (instr(fold(a.title),:search)>0 OR instr(fold(a.sapo),:search)>0
                       OR instr(fold(a.article_id),:search)>0)
            )) ORDER BY rank LIMIT :limit"""
        rows = self._rows(sql, dict(run=run_id, cycle=cycle, at=snapshot["at"],
                                    half_life=half_life, search=search.strip().casefold(),
                                    limit=limit, dataset=run["dataset"]))
        at = datetime.fromisoformat(snapshot["at"])
        for row in rows:
            last = row["last_published_at"]
            if row["status"] == "closed" and last and at - datetime.fromisoformat(last) <= timedelta(days=7):
                articles = []
                for member in self.members(run_id, cycle, row["cluster_id"], include_body=False):
                    member["published_at"] = datetime.fromisoformat(member["published_at"])
                    articles.append(Article(**member))
                row.update(coverage(articles, at, half_life))
        return rows

    def members(self, run_id: str, cycle: int, cluster_id: str, *, include_body=True) -> list[dict]:
        fields = ARTICLE_LIST + (",a.content_text" if include_body else "")
        return self._rows(f"""
            SELECT {fields} FROM article_history m
            JOIN runs r USING(run_id) JOIN articles a ON a.dataset=r.dataset AND a.article_id=m.article_id
            WHERE m.run_id=? AND m.cluster_id=? AND m.cycle<=? AND m.cycle=(
                SELECT max(x.cycle) FROM article_history x
                WHERE x.run_id=m.run_id AND x.article_id=m.article_id AND x.cycle<=?)
            ORDER BY a.published_at DESC,a.article_id
            """, (run_id, cluster_id, cycle, cycle))

    def article_body(self, run_id: str, article_id: str) -> str:
        row = self.connection.execute("""
            SELECT a.content_text FROM runs r JOIN articles a USING(dataset)
            WHERE r.run_id=? AND a.article_id=?
            """, (run_id, article_id)).fetchone()
        return (row[0] or "") if row else ""

    def hotness(self, run_id: str, cycle: int, cluster_id: str) -> list[dict]:
        rows = self._rows("""
            SELECT h.cycle,c.at,h.hotness_score,v.closed_at FROM coverage_history h
            JOIN cycles c USING(run_id,cycle) LEFT JOIN cluster_versions v USING(run_id,cycle,cluster_id)
            WHERE h.run_id=? AND h.cluster_id=? AND h.cycle<=? ORDER BY h.cycle
            """, (run_id, cluster_id, cycle))
        if rows and rows[-1]["closed_at"] and rows[-1]["cycle"] < cycle:
            last = rows[-1]
            half_life = json.loads(self.run(run_id)["config_json"])["common"]["half_life_hours"]
            rows.extend(self._rows("""
                SELECT cycle,at,decay(?,?,at,?) hotness_score,? closed_at FROM cycles
                WHERE run_id=? AND cycle>? AND cycle<=? ORDER BY cycle
                """, (last["hotness_score"], last["at"], half_life, last["closed_at"],
                       run_id, last["cycle"], cycle)))
        return rows

    def unassigned(self, run_id: str, cycle: int, status=None, limit=500, search="", offset=0):
        return self._rows(f"""
            SELECT {ARTICLE_LIST},m.status,m.last_review_at FROM article_history m
            JOIN runs r USING(run_id) JOIN articles a ON a.dataset=r.dataset AND a.article_id=m.article_id
            WHERE m.run_id=:run AND m.cycle<=:cycle AND m.cluster_id IS NULL
              AND (:status IS NULL OR m.status=:status)
              AND (:search='' OR instr(fold(a.title),:search)>0 OR instr(fold(a.sapo),:search)>0
                   OR instr(fold(a.article_id),:search)>0)
              AND m.cycle=(SELECT max(x.cycle) FROM article_history x
                  WHERE x.run_id=m.run_id AND x.article_id=m.article_id AND x.cycle<=:cycle)
            ORDER BY a.published_at DESC,a.article_id LIMIT :limit OFFSET :offset
            """, dict(run=run_id, cycle=cycle, status=status, search=search.strip().casefold(),
                       limit=limit, offset=offset))

    def assignment(self, run_id: str, cycle: int, article_id: str) -> dict | None:
        rows = self._rows("""
            SELECT cluster_id,status,last_review_at FROM article_history
            WHERE run_id=? AND article_id=? AND cycle<=? ORDER BY cycle DESC LIMIT 1
            """, (run_id, article_id, cycle))
        return rows[0] if rows else None

    def lineage(self, run_id: str, cycle: int) -> list[dict]:
        return self._rows("SELECT kind,from_id,to_id FROM lineage WHERE run_id=? AND cycle=? ORDER BY ordinal",
                          (run_id, cycle))

    def export_csv(self, run_id: str, cycle: int, cluster_id=None) -> bytes:
        self.cycle_info(run_id, cycle)
        cursor = self.connection.execute(f"""
            SELECT m.cluster_id,m.status,m.last_review_at,{ARTICLE_LIST} FROM article_history m
            JOIN runs r USING(run_id) JOIN articles a ON a.dataset=r.dataset AND a.article_id=m.article_id
            WHERE m.run_id=? AND m.cycle<=? AND (? IS NULL OR m.cluster_id=?) AND m.cycle=(
                SELECT max(x.cycle) FROM article_history x WHERE x.run_id=m.run_id
                AND x.article_id=m.article_id AND x.cycle<=?) ORDER BY a.published_at,a.article_id
            """, (run_id, cycle, cluster_id, cluster_id, cycle))
        out = io.StringIO(newline="")
        writer = csv.writer(out)
        writer.writerow(column[0] for column in cursor.description)
        writer.writerows(cursor)
        return out.getvalue().encode("utf-8-sig")


class Writer(Reader):
    def __init__(self, path: Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path, timeout=30)
        self._prepare_connection()
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.executescript(SCHEMA)

    def create_run(self, run_id: str, method: str, dataset: str, config: dict, articles) -> None:
        values = ",".join("?" for _ in range(len(ARTICLE_FIELDS) + 1))
        with self.connection:
            self.connection.execute("INSERT INTO runs VALUES (?,?,?,?,?,?)", (
                run_id, method, dataset, "running", iso(datetime.now(timezone.utc)),
                json.dumps(config, ensure_ascii=False, sort_keys=True),
            ))
            self.connection.executemany(f"INSERT OR IGNORE INTO articles VALUES ({values})", (
                (dataset, *(iso(article.published_at) if field == "published_at"
                             else getattr(article, field) for field in ARTICLE_FIELDS))
                for article in articles
            ))

    def last_cycle(self, run_id: str) -> int:
        result = self.connection.execute("SELECT max(cycle) FROM cycles WHERE run_id=?", (run_id,))
        value = result.fetchone()[0]
        return value if value is not None else -1

    def load_checkpoint(self, run_id: str) -> dict | None:
        row = self.connection.execute("SELECT state FROM checkpoints WHERE run_id=?", (run_id,)).fetchone()
        # Internal simulation state. Resume is intended for locally produced experiment databases.
        return pickle.loads(zlib.decompress(row[0])) if row else None

    def _checkpoint(self, run_id: str, state: dict) -> None:
        blob = zlib.compress(pickle.dumps(state, protocol=5), level=1)
        self.connection.execute("INSERT OR REPLACE INTO checkpoints VALUES (?,?)", (run_id, blob))

    def save_progress(self, run_id: str, state: dict, status: str) -> None:
        with self.connection:
            self._checkpoint(run_id, state)
            self.connection.execute("UPDATE runs SET status=? WHERE run_id=?", (status, run_id))

    def save_cycle(self, run_id: str, summary: dict, versions, scores, mappings, lineage,
                   checkpoint=None, status="running") -> None:
        cycle = summary["cycle"]
        values = ",".join("?" for _ in range(len(CYCLE_FIELDS) + 1))
        with self.connection:
            self.connection.execute(f"INSERT INTO cycles VALUES ({values})",
                                    (run_id, *(summary[key] for key in CYCLE_FIELDS)))
            self.connection.executemany("INSERT INTO cluster_versions VALUES (?,?,?,?,?,?,?,?)", (
                (run_id, cluster_id, cycle, *values) for cluster_id, values in versions.items()
            ))
            self.connection.executemany("INSERT INTO coverage_history VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (
                (run_id, cycle, cluster_id, *(values[key] for key in COVERAGE_FIELDS))
                for cluster_id, values in scores.items()
            ))
            self.connection.executemany("INSERT INTO article_history VALUES (?,?,?,?,?,?)", (
                (run_id, article_id, cycle, *values) for article_id, values in mappings.items()
            ))
            self.connection.executemany("INSERT INTO lineage VALUES (?,?,?,?,?,?)", (
                (run_id, cycle, ordinal, *item) for ordinal, item in enumerate(lineage)
            ))
            if checkpoint is not None:
                self._checkpoint(run_id, checkpoint)
            if status != "running":
                self.connection.execute("UPDATE runs SET status=? WHERE run_id=?", (status, run_id))
