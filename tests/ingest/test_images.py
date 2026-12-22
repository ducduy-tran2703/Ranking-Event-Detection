"""Tách ảnh bài báo (`eventrank.ingest.images`) — không mạng, không DB.

Fixture `tests/fixtures/images/<source>/*.json`: Bronze THẬT thu gọn (đoạn văn cắt ngắn, bỏ script/style; báo giữ cả
trang thì chỉ giữ thân bài + og:image + một logo đầu trang để kiểm loại ảnh ngoài thân bài). Kết quả mong đợi đã xem
tay trên trang gốc (01/12/2026).
"""
import json
from pathlib import Path

import pytest

from eventrank.ingest.images import (
    EXTRACTOR_VERSION,
    MAX_IMAGES,
    SOURCES,
    extract_images,
    extract_page_images,
    normalize_url,
)

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "images"

# (báo, file) → (số ảnh, đuôi URL ảnh đầu hoặc None, đầu chú thích ảnh đầu)
EXPECTED = {
    ("baochinhphu", "9c05e1360089f0b7.json"): (
        3, "/thumb_w/777/334894974524682240/2026/11/13/1-17945760924591669658595.jpg",
        "Tổng Bí thư, Chủ tịch nước Tô Lâm tiếp Đặc phái viên"),
    ("baochinhphu", "012908e01a760fc9.json"): (
        2, "-chuong-tang-truong-moi1-17925132477111121484309.jpg", "Tại Đại hội đồng cổ đông"),
    ("dantri", "1a25f830924b7fef.json"): (
        3, "/thumb_w/1020/2026/11/05/bt-ngo-van-tuan-cropped-1793880370882.jpg", "Bộ trưởng Bộ Tài chính Ngô Văn Tuấn"),
    ("dantri", "4e0de7902b62e23c.json"): (
        5, "/thumb_w/1020/2026/08/06/pho-tong-thong-my-jd-vance-reuters11zon-1786020204441.jpg",
        "Phó Tổng thống Mỹ JD Vance"),
    ("nhandan", "3e50819fee68db36.json"): (5, None, "Cháu ngoại liệt sĩ Ngô Hạnh Phúc"),
    ("nhandan", "f233a3e96dcefdb9.json"): (4, "/abb1.jpg.avif", "Đội tuyển bóng bàn Việt Nam"),
    ("qdnd", "6712e87890860db9.json"): (
        4, "/upload_2224/d2aef7940d658d3bd474.jpg?dpi=150&quality=100&w=870", "Thượng tướng Nguyễn Quang Ngọc"),
    ("qdnd", "0d8927419eddfa3f.json"): (                    # tên file có dấu cách → %20
        6, "/upload_1021/tq%201.jpg?dpi=150&quality=100&w=870", "Lãnh đạo Ủy ban MTTQ Việt Nam tỉnh Tuyên Quang"),
    ("thanhnien", "2eac48b0d47504ab.json"): (2, None, "Tổng Bí thư, Chủ tịch nước Tô Lâm và Thủ tướng Nhật Bản"),
    ("thanhnien", "432609382a2dbeb4.json"): (
        4, "/ban-sao-cua-canh-tay-tuoi-md-ok-anh-dung-luong-lon-1-179490531275941972215.jpg",
        "Hệ thống cánh tay tưới hiện đại"),
    ("tuoitre", "6943fce5ed43baec.json"): (
        2, "/thumb_w/730/471584752817336320/2026/9/7/25128-1788783431118369450458.jpg",
        "TS Nguyễn Minh, Hiệu trưởng Trường THPT chuyên Trần Đại Nghĩa"),
    ("tuoitre", "41330aac8891f9cb.json"): (2, None, "Du khách tắm biển tại khu vực đảo Hòn Tằm"),
    ("vietnamnet", "98d772dc84a9787b.json"): (                # giữ nguyên query ký `s=`
        3, "/ten-lua-pantsir-3396.jpg?width=0&s=0t_WAycb_yA-hbG5N_1B7A", "Một hệ thống tên lửa Pantsir của Nga"),
    ("vietnamnet", "d238ccf648101c74.json"): (3, None, "Đại diện Vinamilk"),
    ("vnexpress", "a94c19a37f8f30b9.json"): (
        3, "-1794043826.png?w=1020&h=0&q=100&dpr=1&fit=crop&s=UsHvJWie8cPFmXUSmN0zow", "Cựu HLV Sporting Lisbon"),
    ("vnexpress", "637e3143aa9e5a46.json"): (2, None, "Nhóm bị can và tang vật"),
}


def _load(source, name):
    return json.loads((FIX / source / name).read_text(encoding="utf-8"))


def test_moi_bao_co_it_nhat_hai_fixture():
    assert EXTRACTOR_VERSION == "images-1"
    for s in SOURCES:
        assert len([k for k in EXPECTED if k[0] == s]) >= 2, s


@pytest.mark.parametrize(("source", "name"), sorted(EXPECTED))
def test_fixture_bronze_that(source, name):
    d = _load(source, name)
    n, first, cap = EXPECTED[(source, name)]
    ims = extract_page_images(source, d["raw_html"], d["url"])
    assert len(ims) == n
    assert [i.position for i in ims] == list(range(n))
    assert len({i.url for i in ims}) == n                       # không trùng
    for i in ims:
        assert i.url.startswith("https://") and " " not in i.url
        assert ".svg" not in i.url.lower() and "logo" not in i.url.lower()
        assert "example.org" not in i.url                       # logo đầu trang (ngoài thân bài) bị loại
    if first:
        assert ims[0].url.endswith(first)
    assert ims[0].caption and ims[0].caption.startswith(cap)


def test_extract_images_tren_khung_noi_dung_cung_ket_qua():
    d = _load("qdnd", "6712e87890860db9.json")
    assert [i.url for i in extract_images("qdnd", d["raw_html"])] == \
        [i.url for i in extract_page_images("qdnd", d["raw_html"], d["url"])]


# ---------------------------------------------------------------------- quy tắc chung (HTML tổng hợp)
def test_lazy_load_lay_data_src_bo_placeholder_data_uri():
    html = """<article class="fck_detail"><figure><img src="data:image/gif;base64,R0lGOD"
        data-src="https://i1-vnexpress.vnecdn.net/2026/11/a.jpg?w=1020&amp;s=AbC-9_x" alt="Ảnh A"/>
        <figcaption><p class="Image">  Chú   thích A </p></figcaption></figure></article>"""
    [im] = extract_images("vnexpress", html)
    assert im.url == "https://i1-vnexpress.vnecdn.net/2026/11/a.jpg?w=1020&s=AbC-9_x"   # giữ query ký s=
    assert im.caption == "Chú thích A"
    assert im.alt == "Ảnh A"


def test_qdnd_bo_anh_bai_lien_quan_icon_google_ma_hoa_dau_cach():
    html = """<div class="article-detail"><div itemprop="articleBody">
        <table class="imgEditor"><tr><td><img src="https://file3.qdnd.vn/data/images/0/2026/11/10/u/nguyen tt.jpg?w=870"/>
        </td></tr><tr class="alt_imgEditor"><td><em>Chú thích QĐND</em></td></tr></table>
        <p><img src="/image/google_news_icon.jpg"/></p>
        <div class="article-thumbnail"><img src="https://file3.qdnd.vn/data/images/0/2026/10/22/u/khac.jpeg?w=500"/></div>
        </div></div>"""
    ims = extract_images("qdnd", html, base_url="https://www.qdnd.vn/chinh-tri/bai-1")
    assert [i.url for i in ims] == ["https://file3.qdnd.vn/data/images/0/2026/11/10/u/nguyen%20tt.jpg?w=870"]
    assert ims[0].caption == "Chú thích QĐND"


def test_bo_svg_icon_avatar_anh_nho_va_trung():
    html = """<div data-role="content" class="detail-content">
        <img src="https://cdn2.tuoitre.vn/icons/share.svg"/>
        <img src="https://cdn2.tuoitre.vn/thumb_w/730/a/avatar-tac-gia.jpg"/>
        <img src="https://cdn2.tuoitre.vn/thumb_w/730/a/nho.jpg" width="60"/>
        <img src="https://cdn2.tuoitre.vn/thumb_w/730/a/that.jpg" width="2560"/>
        <img src="https://cdn2.tuoitre.vn/thumb_w/730/a/that.jpg"/>
        <div type="RelatedOneNews"><a><img src="https://cdn2.tuoitre.vn/thumb_w/730/a/lien-quan.jpg"/></a></div>
        </div>"""
    assert [i.url for i in extract_images("tuoitre", html)] == ["https://cdn2.tuoitre.vn/thumb_w/730/a/that.jpg"]


def test_alt_ten_file_bi_bo_duoi_anh_so_bi_cat():
    html = """<div class="article__body"><figure><img data-src="https://cdn.nhandan.vn/images/x/a.jpg.avif"
        alt="ndo_br_vien-dao-tao.jpg" src="data:image/gif;base64,R0"/></figure>
        <figure><img data-src="https://cdn.nhandan.vn/images/y/b.jpg.avif" alt="Covid-19 - Ảnh 2."/></figure></div>"""
    a, b = extract_images("nhandan", html)
    assert a.alt is None
    assert b.alt == "Covid-19"


def test_toi_da_30_anh():
    imgs = "".join(f'<figure><img src="https://images2.thanhnien.vn/a/{i}.jpg"/></figure>' for i in range(40))
    ims = extract_images("thanhnien", f'<div class="detail-content">{imgs}</div>')
    assert len(ims) == MAX_IMAGES == 30
    assert ims[-1].position == 29


def test_chi_nhan_https():
    assert normalize_url("http://a.vn/x.jpg") is None
    assert normalize_url("//cdn.a.vn/x.jpg") == "https://cdn.a.vn/x.jpg"
    assert normalize_url("/x y.jpg", "https://a.vn/bai") == "https://a.vn/x%20y.jpg"
    assert normalize_url("data:image/png;base64,AAA") is None
    assert normalize_url("https://a.vn/%C3%A1.jpg") == "https://a.vn/%C3%A1.jpg"     # không mã hoá hai lần


def test_khong_anh_noi_dung_thi_lay_og_image():
    html = """<html><head><meta property="og:image" content="https://cdn2.tuoitre.vn/og/anh-dai-dien.jpg"/>
        </head><body><div data-role="content" class="detail-content"><p>Chỉ có chữ.</p></div></body></html>"""
    [im] = extract_page_images("tuoitre", html, "https://tuoitre.vn/bai.htm")
    assert (im.position, im.url, im.caption) == (0, "https://cdn2.tuoitre.vn/og/anh-dai-dien.jpg", None)


def test_khong_anh_khong_og_thi_lay_json_ld():
    ld = json.dumps({"@context": "https://schema.org", "@type": "NewsArticle",
                     "image": {"@type": "ImageObject", "url": "https://i1-vnexpress.vnecdn.net/ld.jpg"}})
    html = f"""<html><head><script type="application/ld+json">{ld}</script></head>
        <body><article class="fck_detail"><p>Chữ</p></article></body></html>"""
    [im] = extract_page_images("vnexpress", html, "https://vnexpress.net/bai.html")
    assert im.url == "https://i1-vnexpress.vnecdn.net/ld.jpg"


def test_html_rong_va_bao_la():
    assert extract_images("tuoitre", "") == []
    assert extract_page_images("tuoitre", "", None) == []
    # báo chưa có quy tắc riêng: quy tắc chung trên cả tài liệu
    [im] = extract_images("baomoi", '<div><img src="https://a.vn/x.jpg"/></div>')
    assert im.url == "https://a.vn/x.jpg"
