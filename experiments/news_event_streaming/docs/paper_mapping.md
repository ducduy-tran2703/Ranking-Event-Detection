# Đối chiếu với paper

## P1 · USTORY

Yoon và cộng sự dùng sliding window 7 ngày, trượt 1 ngày. Story summary lưu biểu diễn từ khóa, câu và thời gian theo các pane. Thematic similarity của cặp bài–story kết hợp thông tin câu với phân phối từ khóa của chủ đề. Confidence trong paper dùng softmax với `T=2` và ngưỡng phụ thuộc số story `K`. Mã tác giả có nhánh riêng dùng thematic similarity khi chỉ có một story. Bài không đủ confidence ở lại tập unassigned để xét lại. Mã tác giả dùng spherical K-means trên thematic embeddings tạo từ trọng số từ khóa theo thời gian và vector câu. `N=10` từ khóa và `M=8/18` là tham số báo cáo theo bộ Newsfeed/WCEP. Quy trình công bố không có bước split/merge event ID như NewsLens. [Paper §§4–6](https://arxiv.org/html/2304.04099v3) · [Mã tác giả](https://github.com/cliveyn/USTORY/blob/main/USTORY.py)

## P2 · NewsLens

Laban và Hearst dựng đồ thị trong cửa sổ khoảng 5 ngày, overlap 50%. Một cạnh cần ít nhất bốn từ khóa TF-IDF chung. Louvain tìm cộng đồng. Cộng đồng có đa số thành viên đã thuộc một chủ đề trước đó tiếp nối ID cũ. Khi chủ đề tách, cộng đồng nhỏ hơn nhận ID mới. Khi một cộng đồng hội tụ bài từ các chủ đề cũ, các chủ đề có thể gộp. Mức cosine `0.8` trên histogram từ khóa nối chủ đề cách quãng. Paper mô tả đơn vị story dài hạn và không quy định TTL 7 ngày cho pending. Chi tiết tie-break và ngưỡng hỗ trợ merge/split như trong bản thử nghiệm không được công bố. Khảo sát tìm thấy paper và hệ thống minh họa, chưa tìm được mã triển khai chính thức. [Paper §3.2](https://aclanthology.org/W17-2701.pdf)

## P3 · DBSTREAM

Hahsler và Bolaños cập nhật lần lượt từng quan sát với bán kính lân cận, tâm Gaussian, trọng số fading và trọng số quan sát chung cho từng cặp micro-cluster. Cleanup bỏ cấu trúc đã suy yếu; reclustering lọc micro theo trọng số, nối các cạnh có mật độ chung đủ mạnh và lấy các thành phần liên thông làm macro. Giá trị `0.3` cho intersection factor được thảo luận theo hình học hai chiều. River minh họa cơ chế trên dữ liệu dạng stream. [DBSTREAM gốc](https://doi.org/10.1109/TKDE.2016.2522412) · [Reference của tác giả](https://michael.hahsler.net/stream/reference/DSC_DBSTREAM.html) · [River DBSTREAM](https://github.com/online-ml/river/blob/main/river/cluster/dbstream.py)

Škvorc và cộng sự thử DBSTREAM trong hệ thống tin tức tiếng Slovenia. Hệ thống so sánh độ tương đồng thông qua entity, topic term hoặc tâm cụm, gộp bổ sung hằng ngày và giới hạn story 10 ngày. Các tham số biểu diễn và lịch của thí nghiệm này được xác định riêng cho Silver tiếng Việt. [Paper 2025 §§4.2, 5.3](https://arxiv.org/html/2508.08272v1)

## P4 · Cambi

Cambi và cộng sự dùng TF-IDF, đọc từng tài liệu, lấy trung bình cosine tới toàn bộ thành viên cụm và gán vào cụm tốt nhất nếu điểm vượt ngưỡng đã chọn. Nếu điểm thấp, bài khởi tạo một cụm đơn. Paper ghi nhận `0.35` với TF-IDF và mô tả cách phân cụm hai lớp để phân tích nhiều nguồn. Thí nghiệm này dùng bước single-pass lớp đầu. Phương pháp này không cần pending, noise, merge hay split. Khảo sát chưa tìm được mã triển khai chính thức. [Paper §3](https://drops.dagstuhl.de/entities/document/10.4230/LIPIcs.FUN.2016.9)
