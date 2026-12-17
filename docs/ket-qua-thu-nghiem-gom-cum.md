# Kết quả thử nghiệm và lựa chọn mô hình gom cụm sự kiện

Cập nhật 17/12/2026. Số liệu chi tiết (đủ CI) nằm trong [`ket-qua-thu-nghiem/`](ket-qua-thu-nghiem/). Mọi bảng sinh lại được bằng:

```bash
uv run --group embed python -X utf8 experiments/news_event_streaming/scripts/export_results.py           # phần A
uv run --group embed python -X utf8 experiments/news_event_streaming/scripts/export_results.py --best    # phương án B
uv run --group embed python -X utf8 experiments/news_event_streaming/scripts/export_results.py --p0      # mốc P0 (mục 2.9)
```

**Phần A** là giai đoạn 1 đã chạy xong: 2 mô hình × 4 phương pháp trên tập cặp có nhãn và trên VIMS.
**Phần B** là giai đoạn 2 trên 3 bộ test, có thêm baseline P0: đã chấm bộ tháng 12 (ngày đo 06/12, người duyệt xong
17/12/2026), mục 4.3. Tập vàng 14–15/09 và VIMS chưa chấm ở phần B.

> **17/12/2026:** phần B trên bộ tháng 12 giữ nguyên cấu hình pipeline đang chạy: mô hình cũ, P0 0,83 (mục 4.3). Luật nâng
> hạng `n1` (chỉnh trên 05/12) **chưa đo**: nhóm không chấm mức đáng đưa tin. Xem `handoff/clust-pipeline.md`.
Đọc **mục 5 (giới hạn)** trước khi trích số vào báo cáo.

> **Tập cặp chỉ là bằng chứng phụ.** Các bài cùng đề tài đánh giá gom cụm trên bộ **gán nhãn theo cụm** (mỗi bài một nhãn
> sự kiện/câu chuyện) bằng B-Cubed, AMI, ARI hoặc F1 theo cặp tính trên **mọi** cặp suy ra từ nhãn cụm (Miranda 2018,
> Staykovski 2019, USTORY/SCStory 2023 — xem `nghien-cuu-danh-gia-gom-cum.md`). Bộ gán nhãn theo cặp thường dùng để đo
> độ tương đồng giữa hai bài, tức để so mô hình embedding (AUC ở mục 2.1). Phần A dùng tập cặp vì kho tháng 8–9 chưa có
> nhãn cụm; tập cặp nhỏ (280–340 cặp), rút lệch về cặp khó, và J không phải số đo gom cụm chuẩn. **Quyết định chọn
> phương pháp nằm ở phần B** (3 bộ gán nhãn theo cụm, B-Cubed). Khi viết báo cáo, trình bày J của phần A như kết quả
> sơ bộ, không như kết quả chính.

---

## 1. Thiết lập

### 1.1 Hai mô hình embedding

| Tên trong bảng | Mô hình | Huấn luyện | Ghi chú |
|---|---|---|---|
| **cũ** | `bkai_ft_v1_s44`: `bkai-foundation-models/vietnamese-bi-encoder` fine-tune CoSENT | 27.662 cặp nhãn yếu từ kho tin 08–09/2026 | Mô hình đang dùng trong DB và worker. **Học trên cùng thời kỳ với dữ liệu thử** → có lợi thế trong miền |
| **mới** | PhoBERT-base-v2 fine-tune InfoNCE "trong cùng bài" (τ = 0,05) | Kho riêng của người huấn luyện | Checkpoint chọn theo ARI **trên chính VIMS** (bước 700) → VIMS thiên về mô hình mới |
| mới + proj | Mô hình mới + đầu chiếu 768 → 768 → 256 (ReLU hoặc GELU) đi kèm checkpoint | — | Thử để xem đầu chiếu có giúp không |

Đầu vào mã hoá giống nhau cho mọi mô hình: chuẩn NFC (tiêu đề + ". " + sapo) → tách từ PyVi → mã hoá → chuẩn hoá L2.

### 1.2 Bốn phương pháp gom cụm theo luồng

| Mã | Phương pháp | Ý chính |
|---|---|---|
| P1 | USTORY (Yoon và cs., SIGIR 2023) | Tóm tắt câu chuyện theo chủ đề và thời gian, gán theo độ tin cậy |
| P2 | NewsLens (Laban & Hearst 2017) | Đồ thị trong cửa sổ trượt + Louvain, nối ID chủ đề giữa các cửa sổ |
| P3 | DBSTREAM (Hahsler & Bolaños 2016) | Micro-cluster có phai dần (fading), gộp thành sự kiện mỗi giờ, gộp bổ sung hằng ngày |
| P4 | Cambi | Gán vào cụm có cosine trung bình cao nhất nếu vượt ngưỡng, không thì mở cụm mới |

Cài đặt và các điểm điều chỉnh so với bài gốc: [`experiments/news_event_streaming/docs/`](../experiments/news_event_streaming/docs/).
**Mức ngưỡng** (L66–L90) dịch đồng loạt mọi ngưỡng cosine của một phương pháp; số càng lớn càng chặt.

### 1.3 Dữ liệu và phát lại

- **Kho dữ liệu:** 14.742 bài của 4 báo (Báo Chính phủ 4.437, Nhân Dân 4.340, QĐND 4.269, Dân trí 1.696).
- **Cách phát lại:**
  - 10.000 bài đầu (tới 20/08/2026) dùng để khởi tạo;
  - 4.742 bài 20/08 → 19/09/2026 được phát lại theo đúng thứ tự giờ đăng;
  - bài không được gán quá 7 ngày thì hết hạn; nửa đời độ nóng 24 giờ; P3 gom lại mỗi giờ.

### 1.4 Tập đánh giá

Nhãn cặp: 2 = cùng sự kiện, 1 = liên quan nhưng khác sự kiện, 0 = khác.

| Tập | Số cặp | Cặp cùng sự kiện | Vai trò |
|---|---|---|---|
| Tập chọn | 340 | 79 | **Chỉ dùng để chọn mức ngưỡng** |
| Tập đo | 270 | 62 | Đo một lần. Lấy từ 280 cặp; 10 cặp có bài bị loại khi làm sạch |
| Tập đo, phần "pool" | 76 | 37 | Phần lấy mẫu trung lập, không lấy từ cụm của hệ thống nào |
| Mù 200 từ cụm cũ / mới | 200 + 200 | 80 / 83 | Cặp bài cùng cụm do model cũ L84 / mới L78 gom; người gán **không biết** cặp đến từ đâu |
| VIMS | 1.944 bài, 300 cụm | — | Nhãn ngoài, gom cụm toàn phần (B-Cubed) |

Mọi nhãn cặp do Claude gán theo hướng dẫn 4 mức ([`huong-dan-gan-4-muc.md`](huong-dan-gan-4-muc.md)), chưa phải nhãn người.

### 1.5 Số đo

- **AUC:** khả năng tách cặp "cùng sự kiện" bằng cosine. Không phụ thuộc phương pháp gom và ngưỡng.
- **J** = recall cặp cùng sự kiện − tỉ lệ gộp nhầm cặp khác sự kiện, tính trên phân cụm cuối luồng. J = 0 tương đương gom ngẫu nhiên.
- **Độ chính xác trong cụm (nhãn mù):** tỉ lệ cặp nhãn 2 ("chặt") và tỉ lệ cặp nhãn 0 ("khác sự kiện") trong các cụm hệ thống tạo.
- **VIMS:** B-Cubed P/R/F1, ARI, AMI.
- **CI 95%:**
  - Wilson cho tỉ lệ;
  - bootstrap ghép cặp (4.000 lần) cho J, AUC và các chênh lệch;
  - VIMS: bootstrap lấy lại cụm vàng bằng trọng số, 2.000 lần.

---

## 2. Phần A: kết quả

### 2.1 Tách cặp bằng cosine (AUC)

Bảng đầy đủ: `auc_cap.csv`.

| Tập cặp | n | cũ | mới | mới + proj ReLU | mới + proj GELU | mới − cũ [CI 95%] |
|---|---|---|---|---|---|---|
| Tập chọn | 340 | **0,810** | 0,713 | 0,705 | 0,706 | −0,097 [−0,145; −0,052] |
| Tập đo | 270 | **0,919** | 0,865 | 0,853 | 0,864 | −0,053 [−0,093; −0,017] |
| Tập đo, pool | 76 | **0,812** | 0,775 | 0,759 | 0,764 | −0,037 [−0,137; +0,052] |
| Mù 200, từ cụm mới | 200 | **0,901** | 0,807 | 0,800 | 0,809 | −0,094 [−0,138; −0,053] |
| Mù 200, từ cụm cũ | 200 | **0,859** | 0,780 | 0,790 | 0,792 | −0,079 [−0,127; −0,034] |

- Mô hình cũ cao hơn ở cả 5 tập. Chênh lệch có ý nghĩa ở 4/5 tập; riêng pool (76 cặp) CI còn chứa 0.
- Đầu chiếu proj không cải thiện mô hình mới ở tập nào.

### 2.2 Chọn mức ngưỡng trên tập chọn

Bảng đầy đủ: `luoi_nguong_tap_chon.csv`, gồm cả cấu trúc cụm của mọi lần chạy.

| J (tập chọn) | Cũ: mức tốt nhất | Cũ L84 | Mới: mức tốt nhất | Mới L78 |
|---|---|---|---|---|
| P1 | L84 0,684 | 0,684 | L74 0,626 | 0,616 |
| P2 | L84 0,796 | 0,796 | L78 0,773 | 0,773 |
| P3 | L84 0,771 | 0,771 | L74 0,733 | 0,666 |
| P4 | L76 0,735 | 0,695 | L74 0,685 | 0,659 |

Có hai cách chọn mức để đo trên tập đo:

- **Phương án A (đã chạy trước):** một mức chung cho mỗi mô hình, cũ L84 và mới L78. Hai mức này cũng là cấu hình được gán nhãn mù và chạy trên VIMS.
- **Phương án B (công bằng hơn, phân tích lại):** mỗi mô hình × phương pháp lấy mức có J cao nhất trên tập chọn. Chỉ dùng tập chọn để chọn nên vẫn hợp lệ.

Phương án A chọn mức chung, nên mô hình mới bị đặt ở mức không tối ưu cho P1, P3, P4. Vì vậy cần đọc kèm phương án B.

### 2.3 J trên tập đo (cũ − mới, ghép cặp)

Bảng: `j_tap_do_ghep_cap.csv` (A), `j_tap_do_chon_tot_nhat.csv` (B).

| | A: cũ L84 | A: mới L78 | A: cũ − mới [CI] | B: cũ − mới [CI] (mức) |
|---|---|---|---|---|
| P1 | 0,566 | 0,484 | +0,08 [−0,04; +0,21] | +0,07 [−0,04; +0,18] (L84 so với L74) |
| P2 | 0,765 | 0,710 | +0,06 [−0,02; +0,13] | +0,06 [−0,02; +0,13] (L84 so với L78) |
| P3 | 0,696 | 0,516 | **+0,18 [+0,05; +0,32]** | +0,04 [−0,07; +0,15] (L84 so với L74) |
| P4 | 0,649 | 0,527 | **+0,12 [+0,01; +0,24]** | +0,08 [−0,04; +0,20] (L76 so với L74) |

- Mô hình cũ có J cao hơn ở cả 8 ô.
- Theo A, chênh lệch có ý nghĩa ở P3 và P4. Theo B, cả 4 CI đều chứa 0.
- Kết luận chặt chẽ: **mô hình cũ tốt hơn hoặc ngang, không có phép đo nào mô hình mới tốt hơn.**
- **Proj so với backbone** (cùng mô hình mới): không có ô nào proj tốt hơn có ý nghĩa; tệ hơn có ý nghĩa ở P2 (ReLU −0,09, GELU −0,15) và P4 (ReLU −0,12) theo A.

### 2.4 So các phương pháp với nhau (mô hình cũ L84, tập đo)

Bảng: `j_so_sanh_phuong_phap_model_cu.csv`.

| Chênh J | Tập đo (270) | Pool (76) |
|---|---|---|
| P2 − P1 | **+0,20 [+0,07; +0,33]** | **+0,30 [+0,06; +0,56]** |
| P3 − P1 | +0,13 [−0,03; +0,29] | **+0,36 [+0,06; +0,66]** |
| P4 − P1 | +0,08 [−0,10; +0,26] | **+0,38 [+0,03; +0,71]** |
| P2 − P3 | +0,07 [−0,05; +0,19] | −0,07 [−0,26; +0,13] |
| P2 − P4 | +0,12 [−0,02; +0,25] | −0,08 [−0,29; +0,13] |
| P3 − P4 | +0,05 [−0,04; +0,14] | −0,01 [−0,16; +0,13] |

P1 kém nhất. P2, P3 và P4 không tách được nhau bằng J theo cặp.

### 2.5 Độ chính xác trong cụm (nhãn mù, 50 cặp mỗi ô)

Bảng: `nhan_mu_trong_cum.csv`.

| | Chặt (nhãn 2): cũ | Chặt: mới | Khác sự kiện (nhãn 0): cũ | Khác sự kiện: mới | Khác sự kiện, cũ − mới [CI] |
|---|---|---|---|---|---|
| P1 | 0,34 | 0,34 | 30% | 36% | −6 [−24; +12] |
| P2 | 0,32 | 0,46 | 24% | 28% | −4 [−20; +14] |
| P3 | 0,40 | 0,44 | **14%** | 28% | −14 [−30; +2] |
| P4 | **0,54** | 0,42 | **12%** | 36% | **−24 [−40; −8]** |

- Cụm của mô hình cũ ít bị trộn sự kiện khác hơn.
- P3 và P4 của mô hình cũ có tỉ lệ khác sự kiện thấp nhất (12–14%).
- Tỉ lệ "chặt" thấp ở mọi ô là vì nhiều cặp được gán nhãn 1 (liên quan nhưng khác sự kiện, ví dụ hai phiên họp của cùng một hội nghị).

### 2.6 Cấu trúc cụm (cuối luồng)

Lấy từ `luoi_nguong_tap_chon.csv`.

| | P1 | P2 | P3 | P4 |
|---|---|---|---|---|
| Cũ L84: cụm lớn nhất | 136 | 144 | 114 | 101 |
| Cũ L84: số cụm kéo dài > 30 ngày | 10 | 1 | 6 | 2 |
| Mới L78: số cụm kéo dài > 30 ngày | 10 | 7 | 9 | 8 |

Cụm kéo dài là chuỗi tin định kỳ, kiểu "Bản tin nông sản" hay giá vàng. Chuỗi này vẫn xuất hiện ở mọi phương pháp: cần một luật cho tin định kỳ ở bước sau.

### 2.7 Ca cụ thể (mô hình cũ L84)

- Chuyến thăm Pháp: P1, P2, P3 mỗi phương pháp gom 1 cụm (68–70 bài khớp từ khoá, trên khoảng 90 bài); P4 tách thành nhiều cụm.
- Mông Cổ: sạch ở P3 và P4; P1 và P2 gộp nhầm với chặng Hàn Quốc.
- Nga: cụm gộp nhầm các bài về Diễn đàn Kinh tế Phương Đông ở Vladivostok.
- Thi lại Tuyên Quang: 34/35 bài đúng ở cả 4 phương pháp.

### 2.8 VIMS

Bảng: `vims_bcubed.csv` (mọi lần chạy), `vims_chenh_lech.csv`.

| Cấu hình | Precision | Recall | B-Cubed F1 [CI 95%] | ARI | AMI |
|---|---|---|---|---|---|
| Mốc: mỗi bài một cụm | 1,000 | 0,154 | 0,267 [0,261; 0,274] | 0,000 | 0,000 |
| Tham chiếu trần, agglo biết trước K = 300: cũ | 0,907 | 0,964 | 0,934 [0,919; 0,948] | 0,847 | 0,945 |
| Tham chiếu trần, agglo biết trước K = 300: mới | 0,900 | 0,958 | 0,928 [0,914; 0,941] | 0,875 | 0,944 |
| P1: cũ L84 / mới L78 | 0,908 / 0,892 | 0,915 / 0,934 | 0,911 / 0,912 | 0,794 / 0,830 | 0,918 / 0,926 |
| P2: cũ L84 / mới L78 | 0,876 / 0,834 | 0,919 / 0,935 | 0,897 / 0,881 | 0,748 / 0,697 | 0,909 / 0,898 |
| P3: cũ L84 / mới L78 | 0,949 / 0,939 | 0,878 / 0,907 | 0,912 / 0,923 | 0,876 / 0,885 | 0,922 / 0,934 |
| P4: cũ L84 / mới L78 | 0,963 / 0,960 | 0,811 / 0,859 | 0,880 / 0,907 | 0,847 / 0,877 | 0,896 / 0,921 |
| **P0 (agglo-48h đang chạy trên dev): cũ, ngưỡng 0,83** | 0,956 | 0,849 | 0,899 [0,884; 0,914] | 0,864 | 0,911 |

Chênh F1 cũ − mới [CI 95%]:

| P1 | P2 | P3 | P4 |
|---|---|---|---|
| −0,001 [−0,014; +0,011] | +0,016 [+0,000; +0,031] | −0,011 [−0,023; +0,001] | −0,027 [−0,039; −0,013] |

Chênh F1 so với mốc P0, cùng mô hình cũ (Pk ở L84 − P0 ở 0,83), ghép cặp [CI 95%] — thêm ngày 08/12/2026 sau khi đưa P0
vào khung phát lại (`methods/agglo_window.py`, dùng thẳng `recluster`/`reconcile` của worker):

| P1 − P0 | P2 − P0 | P3 − P0 | P4 − P0 |
|---|---|---|---|
| +0,012 [−0,001; +0,025] | −0,002 [−0,018; +0,013] | **+0,013 [+0,003; +0,023]** | −0,019 [−0,031; −0,006] |

- Trên VIMS, P3 nhỉnh hơn P0 với CI nằm trên 0; P4 kém hơn P0. Đây **chưa** phải căn cứ chọn: luật chọn (mục 3) dùng bộ
  tháng 12; VIMS có giờ đăng giả nên cửa sổ 48 giờ của P0 cắt cụm theo thứ tự xáo ngẫu nhiên, bất lợi cho P0.
- VIMS gần bão hoà: mọi cấu hình nằm trong khoảng 0,88–0,92, sát mức trần 0,93.
- Mô hình mới nhỉnh hơn ở P4, còn lại ngang nhau. Đây là kết quả trên tập mà mô hình mới đã dùng để chọn checkpoint.
- Giờ đăng trên VIMS là giả (xáo ngẫu nhiên, cách nhau 2 phút), nên VIMS không kiểm được phần thời gian của các phương pháp luồng.
- **Sửa lỗi so với báo cáo nội bộ trước:** CI cũ của VIMS (`scores.txt`, `compare.txt`) lệch lên trên và có khi không chứa giá trị điểm. Số ở đây đã tính lại theo cách trong mục 1.5.

### 2.9 Mốc P0 trên tập cặp (thêm 08/12/2026)

P0 = gom cụm đang chạy trên dev (agglo average-linkage, cửa sổ 48 giờ, `reconcile` giữ id), chạy trong cùng khung phát
lại, cùng kho, cùng INIT với P1–P4. Lưới ngưỡng: cũ 0,75–0,87, mới 0,58–0,86 (lưới đầu 0,79–0,87 / 0,66–0,86 cho cực
đại ở mép nên đã mở rộng). Bảng: `luoi_nguong_tap_chon.csv` (dòng P0), `j_so_sanh_voi_p0.csv`.

| Mô hình | Mức tốt nhất trên tập chọn | Recall cùng sự kiện | Gộp nhầm khác sự kiện | J [CI 95%] |
|---|---|---|---|---|
| cũ | 0,79 | 0,810 | 0,047 | 0,764 [0,665; 0,853] |
| cũ, **0,83 đang triển khai** | — | 0,722 | 0,029 | 0,692 [0,585; 0,785] |
| mới | 0,62 | 0,810 | 0,058 | 0,752 [0,652; 0,842] |

J trên tập đo 280 cặp, mỗi phương pháp ở mức tốt nhất của nó trên tập chọn (quy trình B), trừ P0, ghép cặp [CI 95%]:

| Mô hình cũ | − P0 0,79 | − P0 0,83 (đang chạy) |
|---|---|---|
| P1 L84 | −0,086 [−0,255; +0,080] | −0,067 [−0,238; +0,102] |
| P2 L84 | **+0,113 [+0,007; +0,223]** | **+0,132 [+0,022; +0,248]** |
| P3 L84 | +0,044 [−0,097; +0,180] | +0,064 [−0,055; +0,183] |
| P4 L76 | −0,001 [−0,136; +0,133] | +0,019 [−0,108; +0,151] |

- Ngưỡng 0,83 đang chạy chặt hơn mức tốt nhất trên tập chọn (0,79): ít gộp nhầm hơn nhưng bỏ sót nhiều cặp cùng sự kiện.
- Trên tập cặp, chỉ P2 hơn P0 với CI nằm trên 0; P3 hơn nhưng CI chứa 0. Trên tập 76 cặp khó (`do_pool_76`) không cặp
  so sánh nào có ý nghĩa.
- Luật chọn ghi trước (mục 3) chỉ định P3 là ứng viên thay P0 và dùng bộ tháng 12; **không đổi luật sau khi thấy số**.
  P2 sẽ được báo cáo đầy đủ ở phần B như một kết quả phụ.

---

## 3. Lựa chọn rút ra từ phần A

1. **Mô hình: giữ mô hình cũ `bkai_ft_v1_s44`.**
   - AUC cao hơn ở 5/5 tập (4/5 có ý nghĩa).
   - J cao hơn ở 8/8 ô.
   - Cụm ít trộn sự kiện khác hơn.
   - Mô hình mới chỉ ngang hoặc nhỉnh hơn trên VIMS, tập vốn thiên về nó.
   - Đầu chiếu proj không giúp.
   - Ưu điểm phụ: đây là mô hình đang chạy trong DB và worker, không phải embedding lại.
2. **Phương pháp: loại P1.** P2, P3, P4 không tách được nhau bằng số đo cặp.
   - P3 và P4 cho cụm sạch hơn (nhãn mù) nhưng P4 tách vụn hơn (recall VIMS 0,81).
   - P3 cân bằng nhất ở mức cũ L84: F1 VIMS 0,912, khác sự kiện 14%.
   - **Chưa chốt phương pháp** ở phần A, vì chưa so với cách gom đang chạy trên dev (P0: agglo trung bình, ngưỡng 0,83, cửa sổ 48 giờ; B-Cubed F1 0,967 [0,955; 0,976] trên tập vàng 15/09, cùng mô hình cũ).
3. **Luật chọn ở phần B (ghi trước khi chạy):**
   - P3 chỉ thay P0 nếu chênh F1 ghép cặp trên bộ tháng 12 có CI nằm trên 0.
   - Nếu ngang nhau, P3 phải có `event_id` ổn định hơn và độ trễ thấp hơn.
   - Nếu không, giữ P0.

---

## 4. Phần B: 3 bộ test (đã chấm bộ tháng 12)

- **Bộ test:**
  - tháng 12/2026: bộ chính, sau thời gian huấn luyện của cả hai mô hình, có người duyệt;
  - tập vàng 14–15/09;
  - VIMS.
- **Bộ tháng 12 (chốt 08/12/2026):** cào bù một lần 28/11 → 08/12 cho 7 báo (Dân Trí bị loại: crawler không đọc được
  sitemap mới của Dân Trí). 28/11–04/12 làm nóng luồng; **06/12 là ngày đo** (đủ 7 báo, mọi chuyên mục, Claude đề xuất
  theo R1–R6, người duyệt trong app); 05/12 chỉ có nhãn Claude, dùng chỉnh ngưỡng luật nâng hạng.
- **Lưới chạy:** 5 phương pháp (P0 + P1–P4) × 2 mô hình. Ngưỡng gom cụm lấy theo tập chọn của phần A (quy trình B), không
  chỉnh trên tháng 12; đo một lần trên ngày 06/12.
- **Số đo:** B-Cubed P/R/F1 kèm CI, AMI, ARI, độ trễ phát hiện, số bài đổi sự kiện, thời gian và RAM. Thêm phần đo nhịp gom 5/15/30/60 phút.
- **Lý do chọn số đo:** [`nghien-cuu-danh-gia-gom-cum.md`](nghien-cuu-danh-gia-gom-cum.md).

### 4.1 Cách chấm (code xong 08/12/2026)

Chấm gom cụm: `experiments/news_event_streaming/scripts/score_testset.py`, số đo trong `src/eventrank/evaluation/streaming_eval.py`.

| Số đo | Định nghĩa | Vai trò |
|---|---|---|
| B-Cubed P/R/F1 | trên phân cụm cuối luồng, bỏ bài "x"; bài chưa gán = cụm 1 bài | **quyết định**; CI 95% bootstrap cụm vàng, so ghép cặp với P0 trên cùng trọng số |
| AMI, ARI | sklearn | **phụ, không CI**: bootstrap theo cụm làm hai số này lệch lên (VIMS P1: ARI 0,794, CI bootstrap [0,813; 0,923] không chứa ước lượng) vì lượt rút thiếu một cụm vàng thì lỗi gộp nhầm biến mất. Chỉ dùng để đặt cạnh số của USTORY/SCStory |
| Đổi sự kiện | số lần một bài đã gán bị chuyển sang cụm khác (lần gán đầu không tính), trên bộ test và cả luồng | độ ổn định `event_id` (luật hoà P0–P3) |
| Độ trễ phát hiện | cụm vàng ≥ 2 báo: từ bài đầu của báo thứ hai tới chu kỳ đầu có hai bài khác báo chung một cụm dự đoán | luật hoà P0–P3; trung vị và p90 (giờ) |
| Thời gian | giây mỗi chu kỳ phát lại (trung vị, p95), bỏ INIT | vận hành |
| Đỉnh RAM | đỉnh bộ nhớ của cả cây tiến trình (`experiments/news_event_streaming/resources.py`) | vận hành; số thô gồm cả Python và dữ liệu, chỉ so giữa các lần chạy cùng điều kiện |

Kiểm tra code chấm trên VIMS (cùng số với bảng 2.8): P0 F1 0,899 [0,884; 0,914]; P3 − P0 = +0,013 [+0,003; +0,023].

Chấm luật nâng hạng: `experiments/news_event_streaming/scripts/score_promotion.py` (chỉnh trên 05/12, đo trên 06/12).
Bỏ `--measure` thì script chỉ chỉnh ngưỡng. Đã chạy như vậy ngày 16/12/2026 trên `t12-old-p0-T83`: bộ ngưỡng chọn (`n1`)
và cả lưới nằm ở `ket-qua-thu-nghiem/nang_hang/`. **Không đo trên 06/12:** ngày 17/12/2026 nhóm quyết định không chấm mức
đáng đưa tin 0/1/2, nên luật nâng hạng không có số đo nào để báo cáo.

- Mỗi giờ từ 07:00 ngày D đến 06:00 ngày D+1. Thành viên sự kiện tại giờ t lấy từ ảnh chụp phân cụm của lần phát lại tại t, không dùng phân cụm cuối luồng. Sự kiện đã nâng mà bị gộp thì cụm nhận đa số bài của nó kế thừa trạng thái nâng.
- Số đo: NDCG@10 (lợi ích 2^mức − 1), P@10, P2@10, báo động giả, độ trễ lên top. CI là bootstrap khối vòng tròn 3 giờ.
- Baseline: ≥ 2 bài (luật hiện tại), ≥ 5 bài, ≥ 2 báo, tăng nhanh nhất trong 3 giờ, top-k theo điểm t2.
- Lưới 384 bộ ngưỡng dựng từ phân vị điểm và vận tốc của riêng ngày chọn; chọn theo NDCG@10.
- **Thiên lệch đã biết:** NDCG lấy danh sách lý tưởng là các cụm vàng có bài trong 24 giờ trước t, nên ưu tiên luật giữ sự kiện lâu (trên dữ liệu tổng hợp, quiet_hours chọn được là 12, kịch lưới). Phải đọc kèm P@10 và báo động giả.

### 4.2 Lệnh chạy (theo thứ tự)

```bash
# 1. lưới phát lại: 15 lần chạy gốc + nhịp 5/15/30 phút cho P0, P3 (mô hình cũ); ghi res_<run>.json (RAM, thời gian)
uv run --group embed --with psutil python -X utf8 experiments/news_event_streaming/scripts/run_grid_thang12.py \
    --dataset data/backfill/window_2026-11-28_2026-12-09.jsonl --init-before 2026-12-05 --cadence 5 15 30
# 2. chấm gom cụm trên ngày đo 06/12, so với P0 đang chạy trên dev
.venv/Scripts/python.exe -X utf8 experiments/news_event_streaming/scripts/score_testset.py \
    --db outputs/news_event_streaming/thang12/replay_thang12.sqlite --testset data/test_sets/thang12_0612 \
    --baseline t12-old-p0-T83 --out docs/ket-qua-thu-nghiem/thang12_bcubed.csv
# 3. luật nâng hạng trên phân cụm của phương pháp được chọn ở bước 2
.venv/Scripts/python.exe -X utf8 experiments/news_event_streaming/scripts/score_promotion.py \
    --db outputs/news_event_streaming/thang12/replay_thang12.sqlite --run t12-old-p0-T83 \
    --dataset data/backfill/window_2026-11-28_2026-12-09.jsonl \
    --tune data/test_sets/thang12_0512 --measure data/test_sets/thang12_0612 --out docs/ket-qua-thu-nghiem/nang_hang
```


### 4.3 Kết quả bộ tháng 12 (ngày đo 06/12, chấm 17/12/2026)

Nhãn: người duyệt xong 60/60 cụm nhiều bài của 06/12, so với đề xuất của Claude chỉ chuyển 3 bài và loại thêm 3 bài (F1
giữa hai bản 0,993). Chấm **456 bài** có mặt trong mọi lần phát lại, bỏ bài "x". Bảng đủ 24 lần chạy (kèm AMI/ARI là số phụ,
RAM, thời gian): [`ket-qua-thu-nghiem/thang12_bcubed.csv`](ket-qua-thu-nghiem/thang12_bcubed.csv).

Mô hình cũ, nhịp gom 60 phút (hàng gốc của lưới); ngoặc vuông là CI 95% bootstrap theo cụm vàng; "so với P0" ghép cặp trên
cùng trọng số:

| Cách gom (mô hình cũ) | B-Cubed F1 | So với P0 | Đổi sự kiện (bộ test / cả luồng) | Phát hiện | Độ trễ trung vị / p90 (giờ) |
|---|---|---|---|---|---|
| Mốc: mỗi bài một cụm | 0,841 [0,798; 0,883] | −0,094 [−0,125; −0,064] | — | — | — |
| Mốc: nháp TF-IDF | 0,765 [0,733; 0,794] | −0,170 [−0,212; −0,130] | — | — | — |
| **P0 ngưỡng 0,83 (đang chạy)** | **0,935** [0,910; 0,957] | — | 69 / 383 | 47/51 | 0,62 / 2,76 |
| P0 ngưỡng 0,79 | 0,942 [0,923; 0,960] | +0,007 [−0,013; +0,026] | 106 / 565 | 51/51 | 0,62 / 1,41 |
| P1 | 0,918 [0,893; 0,939] | −0,017 [−0,038; +0,002] | 0 / 0 | 38/51 | 12,5 / 27,7 |
| P2 | 0,946 [0,929; 0,962] | +0,011 [−0,013; +0,040] | 10 / 106 | 50/51 | 22,4 / 28,9 |
| P3 | 0,935 [0,909; 0,959] | −0,000 [−0,017; +0,015] | 1 / 19 | 45/51 | 0,56 / 2,96 |
| P4 | 0,937 [0,916; 0,955] | +0,001 [−0,015; +0,018] | 0 / 0 | 50/51 | 0,47 / 0,89 |

- "Phát hiện" = số sự kiện vàng có ít nhất 2 báo mà cách gom tìm ra, trên 51 sự kiện như vậy.
- Mốc "mỗi bài một cụm" đã đạt 0,841 vì khoảng 60% số bài là bài lẻ, nên chênh lệch giữa các cách gom bị ép nhỏ.
- Mốc TF-IDF là bản nháp dùng để dựng đề xuất nhãn, nên số của nó có thể bị đẩy lên.

**Mô hình:** mô hình mới thấp hơn mô hình cũ ở cả 8 cấu hình; có ý nghĩa ở P0 (−0,085 [−0,117; −0,049]) và P1 ngưỡng 0,74
(−0,059 [−0,089; −0,025]), các ô còn lại CI chứa 0. Bộ tháng 12 nằm sau thời gian huấn luyện của cả hai mô hình, nên lo ngại
ở mục 5.2 (mô hình cũ được lợi vì học cùng thời kỳ) đã được kiểm: nó vẫn hơn trên dữ liệu mới. **Giữ `bkai_ft_v1_s44`.**

**Áp luật chọn ghi trước (mục 3.3), ở nhịp 5 phút như worker:**

1. F1: P3 − P0 = −0,000 [−0,017; +0,014], CI không nằm trên 0 → ngang nhau.
2. Độ ổn định `event_id`: P3 hơn rõ (đổi sự kiện 1 so với 76 lần trên bộ test; 18 so với 393 trên cả luồng).
3. Độ trễ: trung vị bằng nhau (0,05 giờ), p90 2,09 so với 2,12 giờ, nhưng P3 bỏ sót thêm 2 sự kiện nhiều báo (45/51 so với
   47/51), nên không thấp hơn thật.

**Kết luận: giữ P0 ngưỡng 0,83.** Nếu sau này cần `event_id` ít đổi (ví dụ cho thông báo đẩy) thì P3 là ứng viên, nhưng phải
chuyển vào worker kèm trạng thái micro-cluster lưu trong Postgres.

Điểm khác:

- Nhịp gom 5/15/30/60 phút đổi F1 không quá 0,001; nhịp chỉ ảnh hưởng độ trễ (P0: trễ trung vị 0,62 giờ ở nhịp 60 phút,
  0,05 giờ ở nhịp 5 phút).
- Ngưỡng 0,79 không hơn có ý nghĩa (+0,007 [−0,010; +0,023] ở nhịp 5 phút) và làm bài đổi sự kiện nhiều hơn: không đổi ngưỡng.
- P2 có F1 cao nhất nhưng trễ 22 giờ, không hợp để chạy thời gian thực.

Giới hạn riêng của mục này: một ngày, một người duyệt, 59 cụm vàng nhiều bài (184 bài), CI rộng khoảng ±0,015; chưa có trần
đồng thuận hai người; nhãn bám đề xuất của Claude; chưa có mốc zero-shot của từng mô hình và chưa chia theo mức trùng từ
vựng (giao thức yêu cầu); độ trễ không có CI.

Bộ tiếp theo đã dựng, **chưa duyệt**: `data/test_sets/thang12_0307` (03–07/12, 8 báo kể cả Dân Trí cào bù 17/12/2026,
3.909 bài, đề xuất của Claude có nối sự kiện qua ngày). Bài Dân Trí không có trong các lần phát lại hiện có: muốn chấm cả bộ
thì phải chạy lại lưới.

---

## 5. Giới hạn (phải ghi khi trích dẫn)

1. **Nhãn phần A là của Claude, chưa phải người.** Bộ tháng 12 (phần B) là bộ đầu tiên có người duyệt: một người, và bám
   sát đề xuất của Claude (mục 4.3).
2. **Mô hình cũ học trên cùng thời kỳ 08–09/2026** với dữ liệu phát lại. Lợi thế của nó ở phần A có thể bị phóng đại. Bộ tháng 12 dùng để kiểm điều này.
3. **VIMS thiên về mô hình mới** (checkpoint chọn trên VIMS), đã bão hoà, và có giờ đăng giả.
4. Tập chọn và tập đo nhỏ (79 và 62 cặp dương), nên CI rộng; phần pool chỉ có 76 cặp.
5. Phương án A dùng mức chung cho mỗi mô hình; kết luận chặt chẽ phải dựa trên phương án B và AUC.
6. Mỗi ô nhãn mù có 50 cặp.
7. Phát lại chỉ dùng 4 báo, khoảng 1 tháng.
