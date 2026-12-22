"""Ca biên của tách ảnh (`eventrank.ingest.images`) — không mạng, không DB.

Bổ sung cho tests/ingest/test_images.py (fixture Bronze thật). Ở đây là HTML dựng tay cho từng ca dễ sai: URL tương
đối / `//cdn`, scheme lạ (`javascript:`, `http://`, chữ hoa), placeholder lazy-load, srcset, caption NFD, HTML lỗi.
Ca nào đang SAI so với đặc tả được đánh dấu `xfail(strict=True)` (sửa code xong test sẽ XPASS → bỏ xfail).
"""
import unicodedata
from datetime import UTC, datetime

import pytest

from eventrank.ingest import contract
from eventrank.ingest.images import MAX_IMAGES, extract_images, extract_page_images, normalize_url

VNE = '<article class="fck_detail">{}</article>'
TTO = '<html><body><div data-role="content" class="detail-content">{}</div></body></html>'
BASE = "https://vnexpress.net/bai-1.html"


def urls(images):
    return [im.url for im in images]


# ---------------------------------------------------------------------- URL
@pytest.mark.parametrize(("raw", "base", "expected"), [
    ("/a/b.jpg", BASE, "https://vnexpress.net/a/b.jpg"),                  # tương đối + base
    ("b.jpg", BASE, "https://vnexpress.net/b.jpg"),
    ("../x/c.jpg", "https://vnexpress.net/the-gioi/bai.html", "https://vnexpress.net/x/c.jpg"),
    ("//i.vnecdn.net/a.jpg", None, "https://i.vnecdn.net/a.jpg"),         # protocol-relative, không base
    ("//i.vnecdn.net/a.jpg", "http://vnexpress.net/x", "https://i.vnecdn.net/a.jpg"),   # base http vẫn ép https
    ("https://i.vnecdn.net/a.jpg?w=1020&h=0&s=Ab-_C%2Fd", None,
     "https://i.vnecdn.net/a.jpg?w=1020&h=0&s=Ab-_C%2Fd"),                # giữ nguyên query + %xx đã có
    ("  https://i.vnecdn.net/a.jpg\n", None, "https://i.vnecdn.net/a.jpg"),
])
def test_normalize_url_hop_le(raw, base, expected):
    assert normalize_url(raw, base) == expected


@pytest.mark.parametrize("raw", [
    "javascript:alert(1)", "  JaVaScRiPt:alert(1)", "java\tscript:alert(1)", "vbscript:msgbox(1)",
    "data:image/gif;base64,R0lGOD", "blob:https://x/1", "about:blank", "http://i.vnecdn.net/a.jpg",
    "ftp://x.vn/a.jpg", "/tuong-doi-khong-co-base.jpg", "", None, "https://", "https:///a.jpg",
])
def test_normalize_url_tu_choi(raw):
    assert normalize_url(raw, None) is None


def test_normalize_url_tuong_doi_base_http_bi_bo():
    # base http → kết quả http → không nhận (chỉ https)
    assert normalize_url("/a.jpg", "http://vnexpress.net/bai.html") is None


def test_url_ky_tu_la_duoc_ma_hoa_khong_lot_ra_html():
    out = normalize_url('https://cdn.vn/a b"><script>alert(1)</script>.jpg', None)
    assert out is not None and out.startswith("https://cdn.vn/")
    assert '"' not in out and "<" not in out and ">" not in out and " " not in out


def test_url_unicode_ma_hoa_utf8():
    assert normalize_url("https://cdn.vn/ảnh 1.jpg") == "https://cdn.vn/%E1%BA%A3nh%201.jpg"


@pytest.mark.parametrize("raw", ["HTTPS://cdn.vn/a.jpg", "Https://cdn.vn/a.jpg"])
def test_normalize_url_scheme_chu_hoa_ve_chu_thuong(raw):
    assert normalize_url(raw, None) == "https://cdn.vn/a.jpg"


def test_entity_amp_trong_query_duoc_giai_ma():
    html = VNE.format('<figure><img data-src="https://i.vnecdn.net/a.jpg?w=680&amp;h=0&amp;s=XyZ"></figure>')
    assert urls(extract_images("vnexpress", html)) == ["https://i.vnecdn.net/a.jpg?w=680&h=0&s=XyZ"]


def test_url_tuong_doi_va_protocol_relative_trong_bai():
    html = VNE.format('<img data-src="/2026/a.jpg"><img data-src="//i.vnecdn.net/b.jpg">'
                      '<img data-src="javascript:alert(1)"><img data-src="http://i.vnecdn.net/c.jpg">')
    assert urls(extract_images("vnexpress", html, base_url=BASE)) == [
        "https://vnexpress.net/2026/a.jpg", "https://i.vnecdn.net/b.jpg"]
    # không base: ảnh tương đối bị bỏ, //cdn vẫn nhận
    assert urls(extract_images("vnexpress", html)) == ["https://i.vnecdn.net/b.jpg"]


def test_thuoc_tinh_dau_tien_xau_thi_thu_thuoc_tinh_sau():
    # data-src là javascript: → rơi về src
    html = VNE.format('<img data-src="javascript:x" src="https://i.vnecdn.net/ok.jpg">')
    assert urls(extract_images("vnexpress", html)) == ["https://i.vnecdn.net/ok.jpg"]


# ---------------------------------------------------------------------- lazy-load, srcset, trùng
def test_placeholder_lazy_va_noscript_khong_tao_anh_trung():
    html = TTO.format(
        '<figure><img src="data:image/gif;base64,R0lGOD" data-original="https://cdn2.tuoitre.vn/a/1.jpg">'
        '<noscript><img src="https://cdn2.tuoitre.vn/a/1.jpg"></noscript><figcaption>C1</figcaption></figure>'
        '<figure><img src="https://cdn2.tuoitre.vn/thumb_w/730/a/2.jpg" data-original="https://cdn2.tuoitre.vn/a/2.jpg">'
        '</figure><img src="https://cdn2.tuoitre.vn/a/2.jpg">')            # cùng ảnh 2, bản gốc → trùng tên file
    out = extract_images("tuoitre", html)
    assert urls(out) == ["https://cdn2.tuoitre.vn/a/1.jpg", "https://cdn2.tuoitre.vn/thumb_w/730/a/2.jpg"]
    assert [im.position for im in out] == [0, 1]
    assert out[0].caption == "C1"


def test_srcset_khong_lam_lech_src():
    html = VNE.format('<picture><source srcset="https://i.vnecdn.net/w500.webp 500w">'
                      '<img src="https://i.vnecdn.net/goc.jpg" srcset="https://i.vnecdn.net/x1.jpg 1x, '
                      'https://i.vnecdn.net/x2.jpg 2x"></picture>')
    assert urls(extract_images("vnexpress", html)) == ["https://i.vnecdn.net/goc.jpg"]


def test_srcset_khong_co_src_hien_bi_bo_qua():
    # Hành vi hiện tại (ghi lại, không phải đặc tả): ảnh chỉ có srcset bị bỏ. Trên Bronze thật 01/12 không báo nào
    # chỉ dùng srcset (đều có data-src/src), nên chưa mất ảnh thật.
    html = VNE.format('<img srcset="https://i.vnecdn.net/a.jpg 1x, https://i.vnecdn.net/a2.jpg 2x">')
    assert extract_images("vnexpress", html) == []


def test_cung_url_khac_query_la_trung_theo_ten_file():
    html = VNE.format('<img data-src="https://i.vnecdn.net/a.jpg?w=680&s=1"><img data-src="https://i.vnecdn.net/a.jpg?w=1020&s=2">')
    assert len(extract_images("vnexpress", html)) == 1


# ---------------------------------------------------------------------- kích thước, rác
def test_width_phan_tram_va_bien_100():
    html = VNE.format('<img data-src="https://i.vnecdn.net/a.jpg" width="50%">'
                      '<img data-src="https://i.vnecdn.net/b.jpg" width="99">'
                      '<img data-src="https://i.vnecdn.net/c.jpg" width="100">'
                      '<img data-src="https://i.vnecdn.net/d.jpg" data-width="20px">'
                      '<img data-src="https://i.vnecdn.net/e.jpg" width="0">')
    assert urls(extract_images("vnexpress", html)) == [
        "https://i.vnecdn.net/a.jpg", "https://i.vnecdn.net/c.jpg", "https://i.vnecdn.net/e.jpg"]


def test_toi_da_30_position_lien_tuc():
    html = VNE.format("".join(f'<img data-src="https://i.vnecdn.net/{i}.jpg">' for i in range(45)))
    out = extract_images("vnexpress", html)
    assert len(out) == MAX_IMAGES and [im.position for im in out] == list(range(MAX_IMAGES))
    assert out[-1].url.endswith(f"/{MAX_IMAGES - 1}.jpg")


# ---------------------------------------------------------------------- chú thích
def test_caption_nfd_ve_nfc_gop_khoang_trang():
    nfd = unicodedata.normalize("NFD", "Thủ tướng  phát biểu\n\t tại  hội nghị ")
    assert nfd != unicodedata.normalize("NFC", nfd)
    html = VNE.format(f'<figure><img data-src="https://i.vnecdn.net/a.jpg" alt="{nfd}"><figcaption>{nfd}</figcaption>'
                      "</figure>")
    im = extract_images("vnexpress", html)[0]
    assert im.caption == "Thủ tướng phát biểu tại hội nghị"
    assert unicodedata.is_normalized("NFC", im.caption) and unicodedata.is_normalized("NFC", im.alt)


@pytest.mark.parametrize("cap", ["", "   ", " \n\t"])
def test_caption_rong_la_none(cap):
    html = VNE.format(f'<figure><img data-src="https://i.vnecdn.net/a.jpg" alt="{cap}"><figcaption>{cap}</figcaption>'
                      "</figure>")
    im = extract_images("vnexpress", html)[0]
    assert im.caption is None and im.alt is None


def test_caption_khong_lay_tu_figure_ben_canh():
    html = VNE.format('<figure><img data-src="https://i.vnecdn.net/a.jpg"></figure>'
                      '<figure><img data-src="https://i.vnecdn.net/b.jpg"><figcaption>Của B</figcaption></figure>')
    out = extract_images("vnexpress", html)
    assert [im.caption for im in out] == [None, "Của B"]


def test_data_caption_co_html():
    html = VNE.format('<img data-src="https://i.vnecdn.net/a.jpg" data-caption="&lt;b&gt;Đậm&lt;/b&gt; và  thường">')
    assert extract_images("vnexpress", html)[0].caption == "Đậm và thường"


# ---------------------------------------------------------------------- HTML lỗi / rỗng / không khung
@pytest.mark.parametrize("html", ["", "   ", "\x00\x01<<<>>>", "<html><body><p>chỉ chữ</p></body></html>",
                                  "<article class='fck_detail'></article>"])
def test_html_rong_hoac_khong_co_anh(html):
    assert extract_images("vnexpress", html) == []
    assert extract_page_images("vnexpress", html, BASE) == []


def test_html_hong_the_van_tach_duoc():
    html = '<article class="fck_detail"><p>x<figure><img data-src="https://i.vnecdn.net/a.jpg"<figcaption>C'
    assert urls(extract_images("vnexpress", html)) == ["https://i.vnecdn.net/a.jpg"]


def test_khong_thay_than_bai_khong_lay_anh_bai_lien_quan():
    html = ('<div class="dt-flex dt-flex-col"><div class="dt-p-6"><article class="dt-flex dt-gap-5">'
            '<a href="/bai-khac.htm"><img data-src="https://cdnphoto.dantri.com.vn/x=/zoom/189_126/2026/11/05/'
            'lua-3.jpg"></a><h3><a href="/bai-khac.htm">Bài liên quan</a></h3></article></div></div>')
    assert extract_images("dantri", html) == []


def test_bao_la_dung_ca_trang():
    assert urls(extract_images("bao-la", '<div><img src="https://a.vn/x.jpg"></div>')) == ["https://a.vn/x.jpg"]


# ---------------------------------------------------------------------- og:image / JSON-LD
def test_og_image_tuong_doi_va_http_bi_bo_json_ld_thay_the():
    page = ('<html><head><meta property="og:image" content="http://vnexpress.net/og.jpg">'
            '<script type="application/ld+json">{"@graph": [{"@type": "NewsArticle", '
            '"image": {"url": "https://i.vnecdn.net/ld.jpg"}}]}</script></head>'
            '<body><article class="fck_detail"><p>chữ</p></article></body></html>')
    assert urls(extract_page_images("vnexpress", page, BASE)) == ["https://i.vnecdn.net/ld.jpg"]
    page2 = page.replace("http://vnexpress.net/og.jpg", "/og-tuong-doi.jpg")
    assert urls(extract_page_images("vnexpress", page2, BASE)) == ["https://vnexpress.net/og-tuong-doi.jpg"]


def test_json_ld_hong_khong_sap():
    page = ('<html><head><script type="application/ld+json">{hỏng</script></head>'
            '<body><article class="fck_detail"></article></body></html>')
    assert extract_page_images("vnexpress", page, BASE) == []


def test_co_anh_noi_dung_thi_khong_dung_og():
    page = ('<html><head><meta property="og:image" content="https://i.vnecdn.net/og.jpg"></head><body>'
            + VNE.format('<img data-src="https://i.vnecdn.net/noi-dung.jpg">') + "</body></html>")
    assert urls(extract_page_images("vnexpress", page, BASE)) == ["https://i.vnecdn.net/noi-dung.jpg"]


# ---------------------------------------------------------------------- hợp đồng Silver không đổi
def test_validate_article_bo_qua_khoa_images_content_hash_khong_doi():
    raw = {"url": "https://tuoitre.vn/bai-1.htm", "source": "tuoitre", "category": "Thời sự", "title": "Bài 1",
           "sapo": "Sapo.", "author": None, "published_at": "2026-09-11T07:00:00+07:00",
           "content_text": "Nội dung " * 100}
    now = datetime(2026, 9, 20, tzinfo=UTC)
    a = contract.validate_article(raw, known_sources={"tuoitre"}, now=now)
    b = contract.validate_article({**raw, "images": [{"position": 0, "url": "https://cdn.vn/a.jpg"}]},
                                  known_sources={"tuoitre"}, now=now)
    c = contract.validate_article({**raw, "images": "rác không phải list"}, known_sources={"tuoitre"}, now=now)
    assert a.content_hash == b.content_hash == c.content_hash
    assert a == b == c
