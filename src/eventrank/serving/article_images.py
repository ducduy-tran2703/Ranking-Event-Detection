"""Đọc ảnh bài báo (bảng `article_images`, migration 012) cho API/web.

- `event_images`: ảnh đại diện của MỖI sự kiện, một câu SQL lúc `DbEventStore` nạp (không truy vấn mỗi request).
  Chọn bài thành viên CÓ ít nhất 1 ảnh, sắp `similarity DESC NULLS LAST, is_medoid DESC, published_at ASC` (sự kiện
  1 bài có similarity NULL → vẫn chọn được), lấy ảnh `position` nhỏ nhất của bài đó.
- `thumbnails`: ảnh đầu của một nhóm bài (danh sách bài, trang sự kiện) — một truy vấn.
- `gallery`: mọi ảnh của một bài (trang chi tiết bài).
Bảng chưa có (DB chưa áp 012) → kết quả rỗng, không ném lỗi.
"""
from __future__ import annotations

from typing import Any

import psycopg

EVENT_IMAGE_SQL = """
SELECT DISTINCT ON (ea.event_id) ea.event_id, ai.url, ai.caption, ai.alt, a.article_id, a.source, a.title
FROM event_articles ea
JOIN events e USING (event_id)
JOIN articles a ON a.article_id = ea.article_id
JOIN article_images ai ON ai.article_id = ea.article_id
WHERE e.status IN ('open', 'closed')
ORDER BY ea.event_id, ea.similarity DESC NULLS LAST, ea.is_medoid DESC, a.published_at ASC, a.article_id,
         ai.position ASC
"""


def has_tables(conn: psycopg.Connection) -> bool:
    return bool(conn.execute("SELECT to_regclass('public.article_images') IS NOT NULL").fetchone()[0])


def event_images(conn: psycopg.Connection) -> dict[str, dict[str, Any]]:
    """event_id → {url, caption, alt, article_id, source, article_title}. Gọi được trong transaction đang mở
    (kiểm bảng trước, không để lỗi làm hỏng transaction)."""
    if not has_tables(conn):
        return {}
    return {eid: {"url": url, "caption": caption, "alt": alt, "article_id": aid, "source": source,
                  "article_title": title}
            for eid, url, caption, alt, aid, source, title in conn.execute(EVENT_IMAGE_SQL)}


def thumbnails(conn: psycopg.Connection, article_ids: list[str]) -> dict[str, str]:
    if not article_ids or not has_tables(conn):
        return {}
    return {aid: url for aid, url in conn.execute(
        "SELECT DISTINCT ON (article_id) article_id, url FROM article_images WHERE article_id = ANY(%s) "
        "ORDER BY article_id, position", (list(article_ids),))}


def gallery(conn: psycopg.Connection, article_id: str) -> list[dict[str, Any]]:
    if not has_tables(conn):
        return []
    return [{"url": url, "caption": caption, "alt": alt} for url, caption, alt in conn.execute(
        "SELECT url, caption, alt FROM article_images WHERE article_id = %s ORDER BY position", (article_id,))]
