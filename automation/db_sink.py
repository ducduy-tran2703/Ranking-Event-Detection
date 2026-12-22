"""Load each job's clean_silver export into Postgres through the shared ingest contract.

A per-job marker records success, so an export that missed the database (outage, crash) is picked
up by the next job of that source. Upserts are idempotent, so importing one twice is harmless.

Ảnh bài (trường tuỳ chọn `images` của bản clean_silver, automation/pipeline.py) được ghi vào `article_images`
(method='crawler') SAU khi nhập bài. Lỗi ghi ảnh (vd. DB chưa áp migration 012) chỉ được đếm, không làm hỏng
lần nhập bài.
"""
import json
import logging

from eventrank.common import db
from eventrank.ingest import clock, image_sink, jsonl, sink, sources

MARKER_SUFFIX = ".db-imported"
log = logging.getLogger(__name__)


def pending_exports(root, source):
    exports = sorted((root / "jobs").glob(f"*/clean_silver/{source}.jsonl"),
                     key=lambda path: path.stat().st_mtime)
    return [path for path in exports
            if path.stat().st_size and not path.with_suffix(MARKER_SUFFIX).exists()]


def import_images(conn, exports):
    """Ghi ảnh của các bài trong export đã có trong `articles`. Trả bộ đếm {articles, images, errors}
    (hoặc {skipped} khi DB chưa có bảng)."""
    if not image_sink.tables_exist(conn):
        return {"skipped": "chưa áp migration 012 (article_images)"}
    out = {"articles": 0, "images": 0, "errors": 0}
    rows = {}
    for path in exports:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and isinstance(rec.get("images"), list) and rec.get("article_id"):
                rows[rec["article_id"]] = rec["images"]       # export sau ghi đè export trước
    if not rows:
        return out
    known = {r[0] for r in conn.execute("SELECT article_id FROM articles WHERE article_id = ANY(%s)",
                                        (list(rows),))}
    for article_id, images in rows.items():
        if article_id not in known:
            continue
        try:
            out["images"] += image_sink.replace_article_images(conn, article_id, images, "crawler")
            out["articles"] += 1
        except Exception as exc:  # noqa: BLE001 - một bài lỗi không dừng cả export
            out["errors"] += 1
            log.warning("ghi ảnh bài %s lỗi: %s: %s", article_id, type(exc).__name__, exc)
    return out


def import_pending(root, source):
    """Import every unimported export of `source`. Returns counters; None when there was nothing."""
    exports = pending_exports(root, source)
    if not exports:
        return None
    with db.connect() as conn:
        if clock.read_clock(conn).mode == "replay":
            raise RuntimeError("database clock is in replay mode; refusing to mix in live crawl data")
        sink.sync_sources(conn, sources.load_sources())
        result = jsonl.import_jsonl(conn, [str(path) for path in exports])
        try:
            images = import_images(conn, exports)
        except Exception as exc:  # noqa: BLE001 - ảnh không được làm hỏng việc nhập bài
            images = {"error": f"{type(exc).__name__}: {exc}"}
    for path in exports:
        path.with_suffix(MARKER_SUFFIX).touch()
    return {"files": len(exports), **result.as_dict(), "images": images}
