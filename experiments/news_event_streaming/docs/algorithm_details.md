# Chi tiết thuật toán

## Replay và vòng đời chung

1. Parse thời điểm có offset, quy về UTC và sắp theo `(published_at, article_id)`. Model có thể encode cả corpus trước vì mỗi vector chỉ phụ thuộc bài tương ứng. Khi phân cụm, các thuật toán chỉ lấy vector của các ID đã đến từ replay.
2. Lấy prefix INIT. Đi từ bài đầu theo bước của phương pháp, chặn batch cuối tại `t0` và chặn theo vị trí bài thứ 10.000 khi trùng thời điểm. Cả bốn gọi cùng lịch qua cơ chế cập nhật riêng, không dùng mô hình batch chung.
3. Lưu INIT rồi đi theo `t0 + k × cycle` tới bài cuối. Nếu mốc cuối nằm giữa kỳ, chạy kỳ rút ngắn tới đúng thời điểm bài cuối. Chu kỳ rỗng vẫn kiểm tra TTL và hotness. USTORY có thể xét lại pending và DBSTREAM có thể gộp theo đợt dù chu kỳ không có bài mới.
4. Hết hạn khi `now − last_published_at > 7 ngày`. Bài pending/noise cũ hơn 7 ngày chuyển `expired` và giữ mốc xét cuối. Merge đóng ID nguồn tại mốc gộp và chuyển thành viên sang ID đích. Split của NewsLens tạo ID con và chuyển những bài overlap có bằng chứng sang ID con. Cụm đóng do hết hạn giữ thành viên cuối và không được mở lại.

## P1 · Confidence và seed

1. Loại khỏi summary những đóng góp nằm ngoài 168 giờ. Cộng bài mới chưa gán vào pending.
2. Tính cosine từ pending còn hạn tới các tâm story đang active. Kiểm tra ngưỡng tuyệt đối và cách biệt với ứng viên thứ hai. Gán các bài vượt điều kiện và cộng vector vào summary. Mọi bài trong lần match nhìn cùng một bộ tâm trước cập nhật batch.
3. Dựng đồ thị lân cận của phần pending còn lại theo các khối nhỏ. Thử seed nhiều láng giềng trước, lọc theo cosine tới tâm seed, kiểm tra tối thiểu số bài và novelty với tâm đang active rồi tạo story. Giữ pending chưa đạt để xét lại.

## P2 · Đồ thị cửa sổ và lineage

1. Giữ ID trong cửa sổ lùi 120 giờ và trượt 60 giờ. Tính cosine theo từng khối để lấy top-k và tạo đồ thị trọng số. Chạy Louvain với seed cố định.
2. Tính vote từ những thành viên overlap từng được gán vào ID active. Cộng đồng lớn nhất liên kết chủ đạo với một cha giữ ID cha. Chỉ gộp nhiều cha khi đạt đủ hỗ trợ overlap, tỷ lệ đóng góp và cosine cha–cha.
3. Nhánh nhỏ đủ số bài đã gán của cha tách ID và ghi lineage. Cộng đồng mới đủ kích cỡ có thể nối một event active không chồng thời gian nếu vượt ngưỡng tâm. Nếu chưa đủ hỗ trợ, bài ở trạng thái algorithm noise và được xét lại khi còn trong cửa sổ. Thành viên overlap được đối chiếu theo ID nên không được cộng lại.

## P3 · Micro-cluster, macro-cluster và event

1. Tìm các micro trong bán kính Euclidean khi bài tới. Tạo micro mới nếu không có lân cận. Nếu có, cập nhật trọng số `w × 2^(−λ Δsample) + 1`, dịch tâm Gaussian và cộng fading shared density cho mỗi cặp lân cận. Duy trì hàng đợi các ID gần đây tại micro gần nhất.
2. Cleanup theo số bài và loại micro quá cũ theo giờ thật. Cuối giờ, lấy micro đủ trọng số và các cạnh có mật độ chung tương đối đạt ngưỡng. Thành phần liên thông là macro thô. `minimum_weight`, `fading_factor` và các tỷ số cạnh dùng cùng mốc sample khi so sánh.
3. Ánh xạ article–micro để xét hội tụ. Gán event ID nếu bài đạt cả cosine tâm và cosine trung bình tới các thành viên. Tạo seed mới khi có ít nhất hai bài tương hợp. Macro thô có thể chứa nhiều event ID. Gộp nhờ cùng macro cần hỗ trợ thành viên gần đây của hai bên và các gate tâm, cosine trung bình liên cụm và thời gian. Bài thiếu tín hiệu vẫn là algorithm noise và có thể được xét lại. Macro tách tự thân chưa di chuyển các bài đã gán sang ID mới.
4. Mỗi 24 giờ, lặp gộp cặp active có cosine tâm cao nhất trong tập đủ điều kiện. Tính cosine trung bình liên cụm bằng tích vô hướng của hai vector trung bình giữ nguyên độ dài, không tạo ma trận thành viên toàn cặp. Lưu riêng ID micro, nhãn macro và ID event. Snapshot lưu các thống kê density và checkpoint giữ tâm, trọng số, shared density, counter và deadline gộp.

## P4 · Single-pass average cosine

Duyệt từng bài trong giờ theo thứ tự, loại cụm đã hết hạn tại thời điểm bài trước khi so khớp. Tính `x · (sum_vectors / count)` cho các ID active. Nếu điểm cao nhất đạt ngưỡng thì cập nhật `sum_vectors` và thành viên. Nếu không, mở một cụm đơn. Chuẩn hóa trung bình sẽ thay đổi công thức và không được áp dụng ở bước này.

## Truy vấn snapshot

`article_history` và `cluster_versions` ghi delta theo `(run_id, id, cycle)`. Reader lấy phiên bản cuối có `cycle ≤ cycle được chọn`. `coverage_history` lưu điểm và chỉ số theo chu kỳ khi active, cộng thêm một dòng lúc đóng; sau đó điểm đóng tiếp tục giảm theo công thức trên thành viên cố định. `lineage` lưu tạo, đóng, gộp và tách. Snapshot và checkpoint cùng chu kỳ ghi trong một transaction. Khi resume từ checkpoint trước snapshot đã commit, engine chạy lại các bước đó để dựng state và bỏ qua ghi lịch sử lần hai.
