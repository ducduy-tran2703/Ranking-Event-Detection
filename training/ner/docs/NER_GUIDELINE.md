# Guideline gán nhãn NER — Tin tức tiếng Việt (v1.1)

> v1.1 (29/9/2026, sau phân tích lỗi của model trên tập val): thêm G10 (dấu phẩy phân cấp -> tách span), danh từ mô tả trước địa danh không thuộc span LOC, tước hiệu hoàng gia/tôn giáo không thuộc span PER; `Tổ quốc`, `Thủ đô` đứng một mình không gán.

Mục đích: bộ quy tắc **duy nhất** dùng chung cho LLM gán nhãn, script hậu xử lý và báo cáo.
Mục tiêu downstream là **gom cụm sự kiện**, nên ưu tiên: thực thể phải là **tên riêng cụ thể** giúp phân biệt sự kiện này với sự kiện khác. Danh từ chung → không gán.

---

## 0. Nguyên tắc chung

| # | Quy tắc |
|---|---|
| G1 | Chỉ gán **tên riêng** hoặc **định danh cụ thể** (số hiệu, mã). Danh từ chung, khái niệm, nghề nghiệp, bệnh, tiền tệ, số tiền, ngày tháng, năm học, lớp học → **không gán**. |
| G2 | Gán **mọi lần xuất hiện** trong bài, theo **ngữ cảnh của từng lần** (cùng chuỗi có thể khác nhãn ở hai chỗ khác nhau). |
| G3 | **Flat NER**: không lồng nhau. Khi một tên nằm trong tên dài hơn, chỉ gán span ngoài cùng (`Đại học Quốc gia Hà Nội` = 1 ORG, không tách `Hà Nội`). |
| G4 | Span là **nguyên văn** trong bài, không sửa chính tả, không thêm/bớt ký tự. Không kèm dấu câu, ngoặc, nháy ở hai đầu. |
| G5 | Span **tối đa 16 âm tiết** (tên tổ chức đầy đủ như `Bệnh viện Đại học Y Dược Thành phố Hồ Chí Minh` vẫn hợp lệ). Tên dài hơn (thường là trích yếu, mô tả) mà có dạng ngắn/viết tắt trong bài → gán dạng ngắn; không có → không gán. |
| G6 | Chức danh, danh xưng, học hàm, quan hệ họ hàng **không** thuộc span (xem PER). Nhưng chức danh chứa tên tổ chức thì tổ chức vẫn được gán (`Bộ trưởng Bộ Công an Lương Tam Quang` → ORG `Bộ Công an`, PER `Lương Tam Quang`). Áp dụng cho **mọi** chức danh, kể cả chức danh quen thuộc: `Thủ tướng Chính phủ` → ORG `Chính phủ`; `Chủ tịch Quốc hội` → ORG `Quốc hội`; `Ủy viên Bộ Chính trị` → ORG `Bộ Chính trị`. |
| G7 | Nhãn mẫu `Tiêu đề`, `Sapo`, `Nội dung` không bao giờ là thực thể. |
| G8 | Tên kèm viết tắt trong ngoặc → **hai span cùng nhãn**, không gán dấu ngoặc: `Tổ chức Di cư quốc tế (IOM)` → ORG `Tổ chức Di cư quốc tế` + ORG `IOM`. |
| G9 | Từ viết hoa **chỉ vì đứng đầu câu/đầu tiêu đề** vẫn là danh từ chung: `Mật ong có lợi…`, `Giải đấu diễn ra…`, `Anh là đội trưởng…` (đại từ) → không gán. |
| G10 | **Dấu phẩy ngăn các cấp là ranh giới span**: địa chỉ nhiều cấp và "đơn vị con, cơ quan cha" → **mỗi cấp một span**: `xã Tân Lý Tây, huyện Châu Thành` → LOC `xã Tân Lý Tây` + LOC `huyện Châu Thành`; `Cục Kiểm tra văn bản…, Bộ Tư pháp` → ORG `Cục Kiểm tra văn bản…` + ORG `Bộ Tư pháp`. Lý do: dấu phẩy phân cấp và dấu phẩy liệt kê (`Hà Lan, Nhật Bản`) trông giống hệt nhau; tách thì cấp cha (`Bộ Tư pháp`, `huyện Châu Thành`) thành thực thể riêng, ghép được giữa các bài. **Ngoại lệ:** dấu phẩy nằm **bên trong một tên** (phần sau dấu phẩy không phải một tổ chức/địa danh độc lập) thì giữ một span: `Sở Văn hóa, Thể thao và Du lịch`, `Cục Quản lý Khám, chữa bệnh`, `Luật An toàn, vệ sinh lao động`, tên tác phẩm có dấu phẩy. |

---

## 1. PER — Người

**Gán:** họ tên người thật, kể cả tên nước ngoài, nghệ danh (`Sơn Tùng M-TP`), tên viết tắt có họ (`Nguyễn Văn T.`), biệt danh cố định của lãnh tụ (`Bác Hồ` — gán cả cụm).

**Không đưa vào span:** `ông, bà, anh, chị, em, cô, chú, bác, cụ, thầy`, chức vụ (`Thủ tướng, Chủ tịch, Bộ trưởng, HLV, Đại tá…`), tước hiệu hoàng gia/tôn giáo (`Vua, Nữ hoàng, Quốc vương, Hoàng thân, Hoàng tử, Công chúa, Thái tử, Giáo hoàng, Hòa thượng, Thượng tọa`: `Hoàng thân Faisal bin Farhan Al Saud` → PER `Faisal bin Farhan Al Saud`; `Vua Charles III` → PER `Charles III`), tên tổ chức đứng trước tên người (`Chủ tịch Nhóm J.Bayarmaa` → PER `J.Bayarmaa`), học hàm/học vị (`GS, PGS, TS, ThS, BS, BS.CKII, thạc sĩ, bác sĩ, luật sư`), danh hiệu (`NSND, NSƯT, Anh hùng Lao động, Thầy thuốc ưu tú`).

**Không gán:** nhóm người chung chung (`học sinh, thí sinh, cán bộ, công chức, cựu chiến binh`), nhân vật hư cấu (`Luffy`), động vật (`chó, mèo`), một chữ cái đứng một mình (`anh T.`, `bệnh nhi N.` → không gán `T.`, `N.`). Viết tắt đủ họ tên (`N.V.T.`) và nghệ danh viết hoa (`MONO`) vẫn là PER.

| Câu | Đúng |
|---|---|
| Tổng Bí thư, Chủ tịch nước Tô Lâm | PER `Tô Lâm` |
| Chị Nguyễn Thị Nga cho biết | PER `Nguyễn Thị Nga` |
| thạc sĩ - bác sĩ chuyên khoa 2 Nguyễn Trung Đương | PER `Nguyễn Trung Đương` |
| NSND Thái Hương | PER `Thái Hương` |

## 2. ORG — Tổ chức

**Gán:** cơ quan nhà nước, bộ ngành, đảng, đoàn thể, doanh nghiệp, ngân hàng cụ thể, trường, bệnh viện, viện, CLB thể thao, **đội tuyển**, tổ chức quốc tế, cơ quan báo chí, đơn vị quân đội, **mã cổ phiếu** (`VPB, HPG, MWG`).

**Quy tắc span:**
- Cơ quan + địa danh đi liền → **một span ORG gồm cả địa danh**: `UBND tỉnh Quảng Ninh`, `Sở Y tế TP.HCM`, `Công an TP Hà Nội`, `BHXH Việt Nam`.
- Đội tuyển → gán cả cụm như trong bài: `đội tuyển Việt Nam`, `tuyển Việt Nam`, `U23 Việt Nam`, `đội tuyển nữ Nhật Bản`.
- CLB: `CLB Hải Phòng`, `Hà Nội FC`. Nếu bài thể thao viết trống `Hải Phòng thắng 2-0` (chỉ đội bóng) → ORG.
- Đơn vị con và cơ quan cha **cách nhau dấu phẩy** → hai span (G10): `Vụ Bảo hiểm y tế, Bộ Y tế` → ORG `Vụ Bảo hiểm y tế` + ORG `Bộ Y tế`; `Trường Đại học Y Dược, Đại học Huế` → ORG `Trường Đại học Y Dược` + ORG `Đại học Huế`. Viết liền không dấu phẩy thì là một tên (G3): `Trường Đại học Kinh tế Quốc dân`.

**Danh sách cố định:**
- Luôn ORG: `Quốc hội, Chính phủ, Bộ Chính trị, Ban Bí thư, Ban Chấp hành Trung ương, Mặt trận Tổ quốc Việt Nam, Liên Hợp Quốc, ASEAN, EU, FIFA`.
- Luôn **không gán**: `Nhà nước, Đảng` (đứng một mình), `Trung ương` (đứng một mình), `UBND/HĐND/Sở/Bộ` đứng một mình không kèm tên, `bệnh viện, ngân hàng, doanh nghiệp, nhà trường, trường đại học` (chung chung); `CLB, Công an, Quân đội, Viện, Tập đoàn, Trung tâm` khi **đứng một mình** không kèm tên (`CLB Hải Phòng`, `Viện Pasteur`, `Công an TP Hà Nội` thì gán).

## 3. LOC — Địa điểm

**Gán:** quốc gia, vùng lãnh thổ, châu lục, khu vực (`châu Âu, Đông Nam Á, Trung Đông`), tỉnh/thành/quận/huyện/xã/phường, sông, núi, biển, eo biển, đảo, đường phố, quốc lộ, cầu, sân bay, cảng, sân vận động, công trình, di tích, địa chỉ có tên.

**Quy tắc span:** giữ từ chỉ loại địa danh nếu đứng liền trước tên: `tỉnh Vĩnh Long`, `thành phố Đà Nẵng`, `TP Hà Nội`, `phường Phúc Lợi`, `sông Hồng`, `núi Bà Đen`, `eo biển Hormuz`, `quốc lộ 1`, `sân bay Tân Sơn Nhất`. Viết trống thì gán trống: `Đà Nẵng`.

**Danh từ mô tả đứng trước địa danh không thuộc span** (nó nói địa danh là gì, không phải một phần tên gọi): `thủ đô, vùng, khu vực, bờ biển, ngoại ô`: `thủ đô Praha` → LOC `Praha`; `vùng vịnh San Francisco` → LOC `vịnh San Francisco`; `khu vực Đồng bằng sông Cửu Long` → LOC `Đồng bằng sông Cửu Long`. Ngoại lệ: từ đó là một phần tên cố định (`Vùng Vịnh` khi chỉ các nước Vịnh Ba Tư). `miền Trung`, `miền Bắc`, `xứ Thanh`, `xứ Quảng` là tên gọi cố định -> giữ nguyên cả cụm.

**Địa chỉ nhiều cấp cách nhau dấu phẩy → mỗi cấp một span** (G10): `xã Kim Sơn, tỉnh Đồng Tháp` → LOC `xã Kim Sơn` + LOC `tỉnh Đồng Tháp`; `Austin, Texas, Mỹ` → 3 LOC.

**Tên quốc gia/thành phố luôn là LOC**, kể cả khi đóng vai chủ thể chính trị (`Mỹ áp thuế`, `quan hệ Việt Nam - Trung Quốc`) hoặc làm định ngữ (`người Mỹ`, `thị trường Trung Quốc`). **Ngoại lệ duy nhất:** khi chỉ đội tuyển/CLB → ORG (mục 2).

**Chú ý chữ `Anh`:** chỉ LOC khi là nước Anh (`quân đội Anh`, `Thủ tướng Anh`). Đại từ/tên người (`anh Tuấn`, `Tuấn Anh`) → không phải LOC.

**Không gán:** `hè`, `chung cư`, `khu vực`, `địa phương`, `vùng cao` (chung chung); `Tổ quốc`, `Thủ đô` **đứng một mình** (danh từ chung viết hoa theo thói quen: `bảo vệ Tổ quốc`, `giới trẻ Thủ đô`). Có tên đi kèm thì gán tên: `Thủ đô Hà Nội` → LOC `Hà Nội`; tên riêng chứa từ này vẫn gán cả tên: `Mặt trận Tổ quốc Việt Nam` (ORG).

## 4. EVENT — Sự kiện

**Gán:** giải đấu (`World Cup 2026, SEA Games 33, V-League, Roland Garros` khi là giải), lễ hội có tên, hội nghị/diễn đàn có tên (`Hội nghị APEC, Hội nghị Trung ương 13, Diễn đàn Kinh tế Thế giới`), kỳ họp (`Kỳ họp thứ 10`), bầu cử có tên, kỳ thi quốc gia có tên (`kỳ thi tốt nghiệp THPT 2026`), bão có tên hoặc số (`bão Yagi, bão số 3`), chiến tranh/chiến dịch lịch sử, **giải thưởng** (`Giải thưởng Hồ Chí Minh, Quả bóng vàng 2026, Oscar`).

**Không gán:** `bão, áp thấp nhiệt đới` không có tên/số; `lễ tốt nghiệp, lễ khai mạc, hội thảo, cuộc họp, phiên họp` không có tên riêng; bệnh (`sốt xuất huyết, ung thư vú, hội chứng Brugada, virus Hanta`); `năm học 2026-2027`, `lớp 10`.

**Phân biệt:** `Quốc hội khóa XVI` → ORG (là cơ quan). `Roland Garros` chỉ sân → LOC, chỉ giải → EVENT.

## 5. DOC — Văn bản

**Gán khi có ít nhất một trong hai:**
- (a) **số hiệu**: `Nghị quyết 57`, `Nghị định 100/2019/NĐ-CP`, `Thông tư 52/2024`, `Chỉ thị 07`, `Quyết định số 1234/QĐ-TTg`;
- (b) **tên riêng chính thức** của luật, bộ luật, hiến pháp, hiệp định, công ước, điều lệ: `Luật Đất đai 2024`, `Bộ luật Hình sự`, `Hiến pháp 2013`, `Hiệp định EVFTA`, `Điều lệ Đảng`.

**Span:** chỉ phần tên/số hiệu, **không kèm trích yếu dài**. `Nghị quyết số 57-NQ/TW về đột phá phát triển khoa học…` → DOC `Nghị quyết số 57-NQ/TW`.

**Không gán:** `Thông tư, Nghị định, Luật, Kế hoạch, Đề án` đứng một mình; văn bản chỉ có trích yếu mà không có số (`Nghị quyết của Quốc hội về cơ chế…`); `USD`, số tiền, `lương cơ sở`, `pháp luật`, URL/tên miền.

## 6. PRODUCT — Sản phẩm, nền tảng, tác phẩm

**Gán:** dòng sản phẩm/thiết bị có tên (`iPhone 18 Pro Max`, `Galaxy S26`), phần mềm, ứng dụng, nền tảng số, mạng xã hội có tên (`YouTube, Facebook, TikTok, X, Truth Social, Zalo, ChatGPT`), dịch vụ công có tên (`VNeID, Cổng Dịch vụ công quốc gia`), phương tiện/vũ khí có tên hoặc mẫu (`F-35, Falcon 9, tàu sân bay USS Abraham Lincoln` → gán `USS Abraham Lincoln`), tác phẩm (phim, sách, bài hát, chương trình TV: `The Odyssey`), **chỉ số tài chính** (`VN-Index, HNX-Index, S&P 500`), chứng chỉ có thương hiệu (`IELTS`).

**Phân biệt công ty và sản phẩm:** công ty → ORG (`Google, Meta, Apple, Samsung`), sản phẩm của nó → PRODUCT (`Google Maps, iPhone`).

**Không gán:** công nghệ/khái niệm chung (`AI, trí tuệ nhân tạo, UAV, drone, 5G, mạng xã hội, sách giáo khoa, chung cư`), bảo hiểm/chế độ (`BHYT, BHXH` khi chỉ chế độ), tiền tệ.

---

## 7. Bảng phân xử nhanh (các ca đã gây mâu thuẫn trong dữ liệu v0)

| Chuỗi | Nhãn |
|---|---|
| `VN-Index`, `HNX-Index`, `UPCoM-Index`, `HNX30`, `S&P 500` | PRODUCT |
| `VPB`, `SSI`, `MWG`, `HDB`, `DGW` (mã CK) | ORG |
| `YouTube`, `X`, `Weibo`, `Truth Social` | PRODUCT |
| `Giải thưởng Hồ Chí Minh`, `Giải thưởng Nhà nước…` | EVENT |
| `Quốc hội khóa XVI` | ORG |
| `Nhà Trắng`, `Lầu Năm Góc`, `Điện Kremlin` | ORG (trong tin tức gần như luôn chỉ bộ máy chính quyền) |
| `Quốc khánh` (`Quốc khánh 2/9`) | EVENT (ngày lễ có tên, như `Tết`) |
| `Diễn đàn`, `Đại hội`, `Hội nghị` đứng một mình | không gán (có tên riêng thì gán EVENT: `Diễn đàn Kinh tế Thế giới`) |
| Tạp chí khoa học (`Zootaxa`, `Nature`) | ORG, cùng nhóm cơ quan báo chí |
| `Brent`, `WTI` (giá dầu tham chiếu) | PRODUCT, cùng nhóm chỉ số tài chính |
| `Đài Bắc Trung Hoa` | ORG nếu là đội tuyển, LOC nếu là vùng lãnh thổ |
| `Monaco` | ORG nếu là CLB AS Monaco, LOC nếu là quốc gia |
| `Hải Phòng`, `Hà Nội`, `Thái Lan`, `Việt Nam` | LOC, trừ khi chỉ CLB/đội tuyển → ORG. `Việt Nam và Pháp cam kết…`, `Đại sứ Việt Nam`, `người Việt Nam` → LOC (vẫn phải gán, không bỏ sót) |
| `Tổ quốc`, `Thủ đô` (đứng một mình) | không gán |
| `thủ đô Praha`, `vùng vịnh San Francisco` | LOC `Praha`, LOC `vịnh San Francisco` (bỏ danh từ mô tả) |
| `xã A, huyện B`, `Cục X, Bộ Y` | hai span (G10) |
| `USS Abraham Lincoln` | PRODUCT |
| `The Odyssey` | PRODUCT |
| `BHYT`, `USD`, `AI`, `UAV`, `trí tuệ nhân tạo`, `bệnh viện`, `chung cư`, `virus Hanta` | không gán |
| `Nhà nước`, `Đảng`, `Trung ương` (đứng một mình) | không gán |
| `Tổng Bí thư, Chủ tịch nước`, `Thủ tướng Chính phủ`, `Chủ tịch Quốc hội` | không gán (là chức danh) |

---

## 8. Kiểm soát chất lượng khi không có nhãn tay

(Mục này không được đưa vào prompt; chỉ dùng để đánh giá, xem `src/evaluate_ner_quality.py`.)

Không có người gán tay, chất lượng được đo bằng **tín hiệu tự động** trên cùng bộ 4.000 bài. Kết quả thực tế sau lần gán nhãn thứ 2 (chi tiết trong `03_gan_nhan_lan_2.md`):

| Chỉ số | Lần 1 | Mục tiêu | Lần 2 |
|---|---|---|---|
| Bỏ sót tên riêng phổ biến (≥ 2 âm tiết, viết hoa, được gán ≥ 30 lần) | 17,3% | < 5% | **3,6%** ✅ |
| Bỏ sót trong bài (chuỗi đã gán ≥ 1 lần, lần khác trong bài bị sót) | 0,15%² | < 3% | 3,4% ❌ (EVENT 7,0%, PRODUCT 6,5%) |
| Tổ chức trong chức danh được gán (`Thủ tướng Chính phủ` → `Chính phủ`) | 8/287 | nhất quán | **286/287** ✅ |
| Span vi phạm danh sách "không gán" (mục 1–6) | 2.700 | ≈ 0 | **0** ✅ |
| PER chỉ một chữ cái / tên chung đứng một mình | 28 / 51 | 0 | **0 / 0** ✅ |
| Span > 16 âm tiết | 234 | 0 | **0** ✅ |
| DOC không có số hiệu và không phải tên luật | 1.223 | ≈ 0 | **0** ✅ |
| Tỷ lệ lần xuất hiện mang nhãn thiểu số của chuỗi¹ | 0,4% | — | 2,4% |
| Độ đồng thuận giữa 2 LLM khác họ (F1 span + nhãn, trước trọng tài) | — | > 0,85 | 0,70 ❌ |

¹ ² Lần 1 thấp vì nhãn được áp cho mọi lần xuất hiện của chuỗi và bước chuẩn hóa ép mỗi chuỗi về một nhãn, bất kể ngữ cảnh. Ở lần 2, phần lớn trường hợp là nhãn theo ngữ cảnh đúng mục 7 (ví dụ `Thái Lan` là ORG khi chỉ đội tuyển).

Độ đồng thuận giữa hai model độc lập là **thước đo thay thế cho nhãn tay**: chỗ hai model đồng ý thì giữ, chỗ bất đồng thì cho model thứ ba phân xử theo đúng guideline này.
