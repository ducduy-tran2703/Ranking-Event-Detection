-- 012_article_images.sql — ảnh của bài báo (chỉ URL + chú thích; web hotlink tới CDN của báo, không lưu bytes).
-- ĐÃ ÁP thì KHÔNG SỬA file này — đổi schema bằng file migration mới (xem src/eventrank/common/db.py).
-- Ghi bằng eventrank.ingest.image_sink.replace_article_images (xoá ảnh cũ + chèn mới + upsert lần quét, một
-- transaction). KHÔNG đổi articles.content_hash/updated_at: ảnh không phải nội dung hợp đồng Silver, worker không
-- phải xử lý lại bài khi chỉ ảnh đổi.

CREATE TABLE article_images (
    article_id char(64) NOT NULL REFERENCES articles (article_id) ON DELETE CASCADE,
    position   smallint NOT NULL CHECK (position >= 0),     -- thứ tự xuất hiện trong bài, 0 = ảnh đầu
    url        text NOT NULL CHECK (url LIKE 'https://%'),
    caption    text,
    alt        text,
    PRIMARY KEY (article_id, position)
);

-- Mỗi bài đã quét ảnh MỘT dòng (kể cả 0 ảnh hay lỗi) → `images fetch-pages` không tải lại trang đã quét.
CREATE TABLE article_image_scans (
    article_id        char(64) PRIMARY KEY REFERENCES articles (article_id) ON DELETE CASCADE,
    method            text NOT NULL CHECK (method IN ('bronze', 'page', 'crawler')),
    extractor_version text NOT NULL,                        -- eventrank.ingest.images.EXTRACTOR_VERSION
    n_images          integer NOT NULL DEFAULT 0 CHECK (n_images >= 0),
    status            text NOT NULL CHECK (status IN ('ok', 'failed', 'no_html')),
    error             text,
    scanned_at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX article_image_scans_status_idx ON article_image_scans (status);
