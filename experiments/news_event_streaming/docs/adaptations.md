# Điều chỉnh cho dữ liệu tiếng Việt

| Thành phần | Paper | Bản triển khai | Lý do |
|---|---|---|---|
| P1 biểu diễn | Câu và từ khóa theo theme, pane summaries | Cosine đến tổng vector bài trong cửa sổ 168 giờ, chuẩn hóa lúc so khớp | Tái sử dụng đúng checkpoint 768 chiều |
| P1 confidence | Softmax với `T=2` và ngưỡng theo `K` | Cosine tối thiểu `0.76`; khi có ít nhất hai story, cách biệt điểm nhì tối thiểu `0.025` | Tránh tự gán bài xa khi chỉ có một ứng viên và giữ lại ca mơ hồ |
| P1 seed | Spherical K-means trên thematic embedding với số seed theo `M` | Top 20 cosine, lân cận và độ chặt `0.76`, ít nhất 3 bài, tâm seed cách story đang có theo ngưỡng novelty `0.80` | Giữ bước khám phá seed theo đợt tin ở tập nhỏ và thưa |
| P2 đồ thị | Cạnh nhị phân từ ≥4 từ khóa chung | Cạnh trọng số cosine ≥`0.74` lấy từ top 20 lân cận mỗi bài, Louvain resolution `1.0`, seed `42` | Biểu diễn dense, đồ thị thưa |
| P2 linking | Đa số thành viên cộng đồng, nối qua khoảng dài bằng histogram | Đa số trong thành viên overlap đã có ID active; cộng đồng gián đoạn chỉ nối ID active khi tâm đạt `0.84` và khoảng không chồng lấn | Stream thưa; giữ ID ổn định trong vòng đời 7 ngày |
| P2 split/merge | Nhánh nhỏ tách, cộng đồng chứa hai chủ đề cũ có thể gộp | Split cần ít nhất 2 bài overlap của cha. Merge cần 2 bài/cha, ≥`0.65` overlap nhìn thấy của cha, ≥`0.20` vote cộng đồng và tâm hai cha đạt `0.82` | Giảm gộp do vài bài bắc cầu |
| P3 DBSTREAM | Fading và graph mật độ chung, ví dụ hình học hai chiều | Bán kính Euclidean `0.72`, fading `0.0003`/bài, cleanup mỗi `1000` bài, intersection `0.25`, min weight `1.6` | Giữ cơ chế density trong embedding có L2 norm, với tham số thử nghiệm |
| P3 projection | Macro thay đổi theo connectivity | Gán event qua cosine bài–tâm ≥`0.74` và cosine trung bình bài–thành viên ≥`0.72`. Seed cần ít nhất 2 bài tương hợp. Gộp qua macro cần ít nhất 2 bài gần đây mỗi cha, cosine tâm ≥`0.84`, cosine trung bình liên cụm ≥`0.72` và khoảng không quá 72 giờ | Giữ event ID ổn định ngay cả khi macro thô đổi giữa các chu kỳ, giảm nối chuỗi qua cầu tạm thời |
| P3 hậu xử lý | Ngưỡng khoảng cách biểu diễn tin tức và gộp mỗi ngày | Gộp tâm episode khi cosine ≥`0.83`, cosine trung bình liên cụm ≥`0.72`, khoảng cách giữa khoảng đăng ≤72 giờ, kiểm mỗi 24 giờ | Giảm phân mảnh với biểu diễn bài cố định |
| P4 similarity | Trung bình cosine, `0.35` với TF-IDF | Tích vô hướng của vector bài với vector trung bình giữ nguyên độ dài, ngưỡng dense `0.72`, 1 giờ/snapshot | Giữ đúng phép tính trung bình, đổi ngưỡng do thay không gian biểu diễn |
| Vòng đời | Riêng từng paper | Đóng khi bài mới nhất cũ hơn 168 giờ; pending/noise quá hạn vẫn có lịch sử | Cùng định nghĩa episode, có thể so sánh |
| Hotness | Tiêu chí từng paper | Cộng thể tích bài theo hàm giảm mũ half-life 24 giờ | Cùng thang mức độ được đưa tin |

Các ngưỡng dense là điểm bắt đầu để thử. Mức `0.72`–`0.84` đủ gần để khảo sát độ nhạy trên biểu diễn chuẩn hóa, với gate nối/gộp nghiêm hơn gate đồ thị. Radius `0.72` tương ứng cosine `1 − 0.72²/2 ≈ 0.7408` khi **cả hai** điểm có norm 1. Tâm DBSTREAM cập nhật bằng Gaussian nên có thể có norm khác 1. Xem `paper_original`, `adapted_default` và `tuning_candidates` tại từng YAML.

Mỗi phương pháp có cấu hình thử nghiệm riêng. So sánh trên dashboard mô tả số nhóm, kích cỡ, độ trễ gom tin và lượng bài chưa gán. Để kết luận chất lượng sự kiện cần nhãn đối chiếu độc lập, baseline P4 và khoảng tin cậy phù hợp.
