-- 013_rag_profile_dislikes.sql — thêm chủ đề không muốn xem (dislikes) vào hồ sơ chatbot RAG.
-- Cả interests và dislikes đều là chủ đề tự do (VD: "bóng chuyền", "xây dựng", "bóng đá", "showbiz");
-- không lọc cứng SQL mà để LLM tự lọc theo ngữ nghĩa khi đọc danh sách tin nổi bật.

ALTER TABLE rag_user_profiles
    ADD COLUMN IF NOT EXISTS dislikes text[] NOT NULL DEFAULT '{}'
    CHECK (cardinality(dislikes) <= 10);

COMMENT ON COLUMN rag_user_profiles.dislikes IS
    'Chủ đề người dùng không muốn xem khi hỏi tin chung (VD: bóng đá, showbiz); vẫn trả lời nếu hỏi trực tiếp.';
