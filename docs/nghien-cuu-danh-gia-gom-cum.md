# Đánh giá gom cụm sự kiện và luật "cụm thành sự kiện": tổng hợp tài liệu và lựa chọn cho đề tài

Cập nhật 08/12/2026. Mục đích: chọn **số đo**, **bộ dữ liệu** và **luật nâng cụm thành sự kiện** có căn cứ, trước khi
chạy giai đoạn đo trên bộ test mới. Chỉ ghi điều đã đọc được trong bài gốc; chỗ nào chỉ đọc qua tóm tắt thì ghi rõ.

## 1. Số đo gom cụm trong các bài cùng đề tài

| Bài | Bài toán | Bộ dữ liệu | Số đo | Ghi chú |
|---|---|---|---|---|
| Miranda và cs., EMNLP 2018 [1] | Gom luồng tin đa ngữ thành câu chuyện, online | Từ Rupnik và cs. 2016; test tiếng Anh 8.726 bài, 222 cụm | **F1 theo cặp** (tp/fp/fn trên cặp bài) | Gán vào cụm gần nhất nếu độ tương đồng > ngưỡng τ, không thì mở cụm mới; τ chỉnh trên tập dev |
| Staykovski và cs., Text2Story 2019 [2] | Như trên, so TF-IDF với doc2vec | Bộ của Miranda | F1 chuẩn **và B-Cubed F1** | Tóm tắt: B-Cubed "phù hợp hơn với bài toán" |
| Batch clustering, arXiv 2004.08123 [3] | Như trên | Bộ của Miranda | F1 và **B-Cubed F1** | Báo cáo cả hai |
| USTORY, SIGIR 2023 [4]; SCStory, WWW 2023 [5] | Phát hiện câu chuyện không giám sát trên luồng tin | News14/Newsfeed (16.136 bài, 788 câu chuyện), WCEP18 (47.038/828), WCEP19 (29.931/519), tiếng Anh | **B³-F1, AMI, ARI**, tính trên từng cửa sổ trượt **7 ngày, trượt 1 ngày** rồi lấy trung bình | Chi tiết bộ dữ liệu đọc qua tóm tắt phần sau của bài, cần đối chiếu bản PDF trước khi trích số |
| Amigó và cs., Information Retrieval 2009 [6] | Lý thuyết số đo gom cụm | — | Đề xuất 4 ràng buộc hình thức | **Chỉ B-Cubed precision/recall thoả cả 4 ràng buộc** (đọc từ tóm tắt bài) |
| TDT, Fiscus & Doddington 2002 [7] | Phát hiện và theo dõi chủ đề | Bộ TDT của LDC | Chi phí phát hiện C_det = tổ hợp có trọng số của tỉ lệ bỏ sót và báo động giả | Đơn vị "chủ đề" thô hơn sự kiện của ta, nhưng ý độ trễ phát hiện và báo động giả vẫn dùng được |

**Chốt cho đề tài:**

1. **Số đo chính:** B-Cubed precision, recall, F1, khớp quy tắc 4 của `AGENTS.md`.
   - Tính điểm từng bài một lần trên toàn bộ dữ liệu.
   - CI 95% bằng bootstrap lấy lại **cụm vàng** qua trọng số (`eventrank.evaluation.cluster_eval.boot_weights`).
   - So hai hệ thống bằng chênh lệch ghép cặp trên cùng trọng số.
   - Không dựng lại phân cụm trên mẫu có cụm lặp: cách đó làm CI lệch lên trên (lỗi đã gặp ở `score_vims.py`/`score_vims2.py`).
2. **Số đo phụ:** AMI và ARI (theo USTORY/SCStory), F1 theo cặp (để đối chiếu với Miranda).
3. **Đánh giá theo luồng:** ngoài điểm trên cả bộ, chấm **theo từng ngày** như cách tính theo cửa sổ của USTORY. Sai ở ngày đầu luồng (khởi động lạnh) không được lẫn vào ngày đo.
4. **Số đo vận hành** (từ TDT và handoff worker):
   - độ trễ phát hiện: giờ đăng bài thứ hai khác báo → giờ cụm được nâng hạng;
   - số lượt bài đổi sự kiện (độ ổn định `event_id`);
   - thời gian chạy một vòng và RAM đỉnh.
5. **Không dùng silhouette** cho so sánh mô hình.

## 2. Bộ dữ liệu

| Bộ | Vai trò | Ưu | Hạn chế |
|---|---|---|---|
| **Tháng 12/2026** (mới, 8 báo, 2–3 ngày liền) | **Bộ đo chính** | Sau thời gian huấn luyện của cả hai mô hình; có người duyệt qua app Streamlit | Ít ngày; một người duyệt |
| 14–15/09/2026 (`data/gold_clusters/v1`, 1.496 bài, 6 báo) | Bộ đo phụ, giữ để so với số đã báo cáo của worker | Đã có quy tắc R1–R6, đã kiểm hai vòng | Nhãn Claude; bước kiểm (C) dùng cosine model cũ → nghiêng về model cũ |
| VIMS (`test_set/`, 1.944 bài, 300 cụm) | Kiểm tra độ bền | Nhãn ngoài, không do nhóm làm | Bão hoà (agglo biết K đạt F1 ≈ 0,93); giờ đăng giả; model mới chọn checkpoint trên chính VIMS |
| News14, WCEP18/19 | Không dùng | Chuẩn quốc tế | Tiếng Anh, mô hình của ta là tiếng Việt |

Quy trình bộ tháng 12 (theo `docs/tong-hop.md` mục 10.2):

1. Cửa sổ liền mạch, phủ đủ báo.
2. Gom thô bằng TF-IDF (không dùng mô hình đang được chấm), Claude đề xuất cụm theo R1–R6, người duyệt trong app.
3. Một đoạn khoảng 100 bài do Claude gán lại độc lập để đo độ ổn định.
4. Ngày đầu dùng để chọn ngưỡng, các ngày sau dùng để đo, mỗi cấu hình đo **một lần**.

## 3. Khi nào cụm trở thành sự kiện

### Tài liệu

- **Event Registry** (Leban và cs. 2014) [8]:
  - Giả định "sự kiện đáng kể phải được **vài báo khác nhau** đưa tin".
  - Một cụm "được coi là mô tả một sự kiện nếu có ít nhất một số bài tối thiểu (hệ thống dùng **5 bài**)".
  - Cụm không được cập nhật trong vài ngày bị coi là sự kiện đã qua và rời khỏi tập đang gom. Định kỳ tách cụm (bisecting k-means + BIC) và gộp cụm.
  - Đây đúng kiểu **ngưỡng cứng theo số bài** mà nhóm muốn tránh.
- **Becker, Naaman, Gravano, ICWSM 2011** [9]:
  - Không dùng ngưỡng: huấn luyện bộ phân loại "cụm sự kiện / không phải sự kiện".
  - Bốn nhóm đặc trưng:
    - **thời gian**: lượng tin lệch khỏi mức kỳ vọng;
    - **xã hội**;
    - **chủ đề**: độ chặt quanh một chủ đề trung tâm;
    - **đặc thù nền tảng**.
  - Đánh giá: F1 phân loại, và "**event surfacing**": mỗi giờ xếp cụm theo xác suất là sự kiện rồi đo độ chính xác ở top k. So với baseline chọn **luồng tăng nhanh nhất** (Petrović và cs. 2010).
- **Kleinberg 2002** [10]: phát hiện **bùng nổ** bằng automaton nhiều trạng thái; chuyển trạng thái có chi phí nên tín hiệu không bật tắt liên tục. Đây là cơ sở cho luật có trễ (hysteresis).
- **Tính quan trọng của tin** (Chakraborty và cs. 2019) [11]: phân biệt độ quan trọng theo **biên tập** với theo **độ phổ biến với độc giả** (lượt đọc). Độ quan trọng chỉ rõ dần khi tin cũ đi, nên có mâu thuẫn giữa độ mới và độ quan trọng.

### Đề xuất cho đề tài (sẽ kiểm chứng ở giai đoạn đo)

Mọi cụm đều được lưu dưới dạng **ứng viên**. Cụm được **nâng thành sự kiện** khi điểm đáng đưa tin `N(c, t)` vượt
ngưỡng lên `θ_lên`, và chỉ bị **hạ** khi xuống dưới `θ_xuống < θ_lên`. Dùng hai ngưỡng khác nhau để tin không nhấp nháy, như automaton của Kleinberg.

`N(c, t)` gồm các thành phần đã có trong dữ liệu:

| Thành phần | Căn cứ | Có sẵn ở đâu |
|---|---|---|
| Số nguồn hiệu dụng (báo khác nhau, giảm trọng số bài chép lại) | Event Registry: "vài báo khác nhau" | `trend_scores.n_sources_eff` |
| Bùng nổ: số bài 3 giờ / mức nền theo giờ trong ngày `b_W(t)` | Becker (lệch khỏi mức kỳ vọng), Kleinberg | `trending/score.py` |
| Độ chặt: cosine trung bình tới tâm cụm | Becker (đặc trưng chủ đề) | tính từ `article_embeddings` |
| Độ mới | Điểm decay t2 | `trending/score.py` |

Hộp "Xem nhiều" (độ phổ biến với độc giả [11]) **không dùng**: ngày 08/12/2026 nhóm quyết định không cào hộp này, giữ nguyên logic cào 8 báo.

Dạng khởi đầu, dễ giải thích:
- Nâng hạng khi **(nguồn hiệu dụng ≥ 2 VÀ bùng nổ ≥ β)**, hoặc **điểm t2 ≥ θ_lên**.
- Hạ hạng khi điểm t2 < θ_xuống và quá `closed_after_hours` không có bài mới.
- Ngưỡng β, θ chỉnh trên ngày chọn, đo trên ngày đo.

**Nhãn để đánh giá:** trên bộ tháng 12, mỗi cụm ≥ 2 bài được gán **mức đáng đưa tin**:
- 0 = không phải sự kiện, hoặc tin định kỳ (giá vàng, thời tiết…);
- 1 = sự kiện thường (tác động hẹp, cục bộ);
- 2 = sự kiện quan trọng (tác động rộng, cấp quốc gia/quốc tế, đáng lên trang nhất).

Chấm theo **nội dung và tác động**, không theo số báo đưa: số báo là một thành phần của điểm `N(c, t)`, chấm theo nó
thì nhãn tự khớp với điểm (đánh giá vòng tròn). Claude đề xuất nhãn (cột `newsworthy` của `labels.csv`), người duyệt
trong app; app chỉ hiện ô chấm khi đề xuất có cột này (bộ tháng 12).

**Đánh giá luật nâng hạng** (theo cách "event surfacing" của Becker):
- Mỗi giờ: độ chính xác ở top 10 trong số sự kiện đã nâng hạng.
- **NDCG@10** theo nhãn mức đáng đưa tin.
- Độ trễ nâng hạng.
- Tỉ lệ báo động giả (cổng tuần 8).

Giới hạn: đây là đánh giá kiểu biên tập, không phải lượt đọc thật của độc giả.

**Baseline bắt buộc:**
- luật hiện tại "≥ 2 bài" (`min_so_bai`);
- "≥ 5 bài" (Event Registry);
- "≥ 2 báo";
- "tăng nhanh nhất" (Becker/Petrović);
- top-k theo điểm t2 không có hai ngưỡng.

## 4. Việc kéo theo

1. `worker_runs.step` chưa có giá trị `promote`: thêm bằng migration mới khi cài bước nâng hạng.
2. App duyệt cần thêm trường "mức đáng đưa tin" cho cụm ≥ 2 bài (chỉ bộ tháng 12).
3. Ghi trong báo cáo:
   - mọi nhãn tới nay là của Claude, chỉ bộ tháng 12 có người duyệt;
   - điểm xu hướng được đánh giá bằng nhãn biên tập, không có tín hiệu lượt đọc.

## Nguồn

1. Miranda, Znotiņš, Cohen, Barzdins. *Multilingual Clustering of Streaming News*. EMNLP 2018. https://aclanthology.org/D18-1483/
2. Staykovski, Barrón-Cedeño, Da San Martino, Nakov. *Dense vs. Sparse Representations for News Stream Clustering*. Text2Story@ECIR 2019. https://ir.webis.de/anthology/2019.ecir_workshop-2019text2story.8
3. *Batch Clustering for Multilingual News Streaming*. arXiv 2004.08123. https://arxiv.org/abs/2004.08123
4. Yoon, Lee, Zhang, Han. *Unsupervised Story Discovery from Continuous News Streams via Scalable Thematic Embedding*. SIGIR 2023. https://arxiv.org/abs/2304.04099
5. Yoon và cs. *SCStory: Self-supervised and Continual Online Story Discovery*. WWW 2023. https://arxiv.org/abs/2312.03725
6. Amigó, Gonzalo, Artiles, Verdejo. *A comparison of extrinsic clustering evaluation metrics based on formal constraints*. Information Retrieval 12(4), 2009. https://doi.org/10.1007/s10791-008-9066-8
7. Fiscus, Doddington. *Topic Detection and Tracking Evaluation Overview*. 2002. https://www.nist.gov/node/707546
8. Leban, Fortuna, Brank, Grobelnik. *Event Registry* / *Cross-lingual detection of world events from news articles*. WWW 2014 companion; CEUR-WS Vol-1272. https://www.ceur-ws.org/Vol-1272/paper_19.pdf
9. Becker, Naaman, Gravano. *Beyond Trending Topics: Real-World Event Identification on Twitter*. ICWSM 2011. https://www.cs.columbia.edu/~gravano/Papers/2011/icwsm11-a.pdf
10. Kleinberg. *Bursty and Hierarchical Structure in Streams*. KDD 2002; DMKD 7, 2003.
11. Chakraborty và cs. *Optimizing the recency-relevance-diversity trade-offs in non-personalized news recommendations*. Information Retrieval Journal 2019. https://link.springer.com/article/10.1007/s10791-019-09351-2
