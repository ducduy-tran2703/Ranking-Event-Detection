-- 014_article_terms.sql — từ của bài cho gom cụm P★-sp (TF-IDF), và chỉ mục nhóm bài gần trùng.
-- ĐÃ ÁP thì KHÔNG SỬA file này — đổi schema bằng file migration mới (xem src/eventrank/common/db.py).

-- Từ đã tách của bài (tiêu đề + sapo + thân bài) và trọng số TF-IDF, ba mảng song song. `tf` để đếm IDF trượt cho bài sau;
-- `weights` tính MỘT lần lúc bài được gán vào sự kiện (NULL = chưa gán) nên tâm sự kiện không đổi khi IDF trôi.
-- Đổi cách tách từ hay danh sách từ dừng → lexical_version mới (clustering/lexical.py), không ghi đè dòng cũ.
CREATE TABLE article_terms (
    article_id       char(64) NOT NULL REFERENCES articles (article_id) ON DELETE CASCADE,
    lexical_version  text NOT NULL,
    content_hash     char(64) NOT NULL,                 -- articles.content_hash lúc tách từ
    terms            text[] NOT NULL,
    tf               integer[] NOT NULL,
    weights          real[],                            -- đã chuẩn hoá L2; 0 = từ quá phổ biến lúc đó
    created_at       timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (article_id, lexical_version),
    CHECK (cardinality(tf) = cardinality(terms)),
    CHECK (weights IS NULL OR cardinality(weights) = cardinality(terms))
);

-- articles.dup_group_id có từ migration 001, đến giờ mới ghi (clustering/near_dup.py): chỉ đánh dấu, không xoá bài.
CREATE INDEX articles_dup_group_idx ON articles (dup_group_id) WHERE dup_group_id IS NOT NULL;
