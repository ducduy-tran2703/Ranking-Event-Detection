-- 011_promotion.sql — luật nâng cụm ứng viên thành SỰ KIỆN trên bảng xu hướng (src/eventrank/trending/promote.py).
-- ĐÃ ÁP thì KHÔNG SỬA file này.
--
-- Worker tính luật trong CÙNG transaction với bước `trend` (cùng mốc giờ, cùng thành viên sự kiện), nên không thêm bước
-- mới vào worker_runs: số liệu nằm ở worker_runs.stats.promotion của bước trend, và versions.promotion_version cho API
-- biết bảng xu hướng lấy từ đây.
--
-- Mỗi dòng = một sự kiện ĐANG ĐƯỢC NÂNG tại mốc t, kể cả khi nó không còn là ứng viên (hết bài trong cửa sổ 3 giờ:
-- điểm 0, đứng cuối) cho tới khi bị hạ — đúng danh sách đã chấm khi chỉnh ngưỡng (experiments/news_event_streaming/
-- scripts/score_promotion.py). Bảng xu hướng của web tại t = các dòng ở đây, theo `rank`.
-- `trend_scores` vẫn giữ điểm của MỌI ứng viên (tổng điểm "nổi bật", bảng cũ khi tắt luật).
CREATE TABLE promotion_marks (
    promotion_version  text NOT NULL,                     -- n1, … (configs/pipeline.yaml › promotion; đổi ngưỡng → đổi)
    t                  timestamptz NOT NULL,              -- mốc giờ, cùng lưới với trend_scores
    event_id           text NOT NULL REFERENCES events (event_id),
    rank               integer NOT NULL CHECK (rank >= 1),   -- thứ hạng trong các sự kiện đã nâng tại t
    score              real NOT NULL,                     -- điểm xu hướng tại t; 0 khi không còn là ứng viên
    n_articles         integer NOT NULL,                  -- số bài của sự kiện đến t
    n_articles_3h      integer NOT NULL,                  -- số bài trong cửa sổ (t − W, t]
    n_sources          smallint NOT NULL,                 -- số báo đến t
    n_sources_eff      real NOT NULL,                     -- số nguồn hiệu dụng
    velocity           real NOT NULL,                     -- vận tốc đã chuẩn hoá; 0 khi không còn là ứng viên
    promoted_since     timestamptz NOT NULL,              -- mốc bắt đầu đợt nâng hiện tại
    PRIMARY KEY (promotion_version, t, event_id),
    CHECK (promoted_since <= t)
);
-- Cột trỏ vào events phải có chỉ mục (gộp sự kiện cập nhật qua đây — xem 002_events.sql).
CREATE INDEX promotion_marks_event_idx ON promotion_marks (event_id, t);
CREATE INDEX promotion_marks_rank_idx ON promotion_marks (promotion_version, t, rank);
