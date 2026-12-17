"""Tách ảnh của bài báo từ HTML (thuần: không mạng, không DB).

    extract_images(source, html, base_url=…)      HTML khung nội dung (Bronze `raw_html`) → [ArticleImage]
    extract_page_images(source, page_html, url)   trang bài đầy đủ → [ArticleImage]; không có ảnh nội dung thì
                                                  lấy `og:image` / JSON-LD `image` làm ảnh duy nhất

Chỉ lưu URL + chú thích, KHÔNG tải bytes ảnh: web hiển thị bằng hotlink tới CDN của báo, kèm
`referrerPolicy="no-referrer"` (CDN Dân Trí trả 403 khi Referer là domain lạ, 200 khi không có Referer).

Quy tắc (kiểm trên Bronze thật, 01/12/2026 — số đo trong docs/handoff/anh-bai-bao.md):
- Chỉ lấy ảnh trong THÂN bài (`_RULES[source].bodies`); Bronze của tuoitre/thanhnien/vietnamnet/vnexpress là cả
  trang (logo, icon mạng xã hội, ảnh bài liên quan ở thanh bên…) nên phải thu hẹp về thân bài.
- Bỏ cây con "nhiễu" trước khi gom: hộp bài liên quan (VCCorp `RelatedOneNews`/`kbwscwl-relatedbox`, QĐND
  `article-thumbnail`, Nhân Dân `article-relate`, VietNamNet `ck-cms-insert-news`/`ck-cms-wiki-news`), bảng xếp hạng
  bóng đá (logo đội), `noscript`.
- URL: theo thứ tự thuộc tính của từng báo (`prefer`), bỏ `data:`/placeholder; VCCorp (tuoitre, thanhnien,
  baochinhphu) ưu tiên `src` = bản thu nhỏ `thumb_w/640–777` (ảnh gốc `data-original` thường 2000–2560 px, quá nặng
  cho thẻ); Dân Trí ưu tiên `data-src` (`thumb_w/1020`). `urljoin` với `base_url`, `//host` → https, chỉ nhận
  https, mã hoá khoảng trắng/ký tự ngoài ASCII (QĐND có URL chứa dấu cách), GIỮ nguyên query (VnExpress ký URL bằng
  tham số `s=`).
- Bỏ .svg, icon/logo/avatar, `google_news_icon`, ảnh `width`/`data-width` < 100, ảnh trùng (theo URL và theo tên
  file), tối đa `MAX_IMAGES`.
- Chú thích: `data-caption` / `cms-photo-caption`, rồi `figcaption`/`.PhotoCMS_Caption`/hàng chú thích của bảng ảnh
  (QĐND `tr.alt_imgEditor`, Thanh Niên `td.caption`)/`.desc_cation` (VnExpress slideshow) trong khối ảnh gần nhất.
  `alt` dạng tên file (`ndo_br_x.jpg`) bị bỏ; đuôi "- Ảnh 3." (VCCorp) / "- 2" (Dân Trí) bị cắt.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from importlib import import_module
from typing import Any
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup, Tag

EXTRACTOR_VERSION = "images-1"
MAX_IMAGES = 30
MIN_WIDTH = 100

SOURCES = ("baochinhphu", "dantri", "nhandan", "qdnd", "thanhnien", "tuoitre", "vietnamnet", "vnexpress")


@dataclass(frozen=True, slots=True)
class ArticleImage:
    position: int
    url: str
    caption: str | None = None
    alt: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class _Rule:
    bodies: tuple[str, ...]          # mỗi selector lấy phần tử khớp ĐẦU TIÊN; gom ảnh trong hợp các phần tử
    noise: str                       # cây con bỏ trước khi gom
    prefer: tuple[str, ...]          # thứ tự thuộc tính chứa URL


_DEFAULT_PREFER = ("data-original", "data-src", "src")
_VCC_PREFER = ("src", "data-original", "data-src")
# Hộp bài liên quan / khối chèn của CMS, dùng chung cho mọi báo.
_COMMON_NOISE = ("noscript, script, style, iframe, [type='RelatedOneNews'], [type='RelatedNewsBox'], "
                 ".kbwscwl-relatedbox, .kbwscwlr-list, .readmore-body-box, .box-tinlienquan, .item-related, "
                 ".article-thumbnail, .article-relate, .ck-cms-insert-news, .ck-cms-insert-neww-group, "
                 "[class*='ck-cms-wiki-news'], [class*='ck-cms-football'], .detail-author, .author-info")

_RULES: dict[str, _Rule] = {
    "baochinhphu": _Rule(("div.detail-content",), "", _VCC_PREFER),
    "dantri": _Rule(("#desktop-in-article, div.e-magazine__body",), "", ("data-src", "data-original", "src")),
    "nhandan": _Rule(("figure.article__avatar", "div.article__body"), ".story", ("data-src", "src",
                                                                                "data-large-src")),
    "qdnd": _Rule(("div[itemprop='articleBody']",), "", _DEFAULT_PREFER),
    "thanhnien": _Rule(("div.detail-content, [itemprop='articleBody']",),
                       "#tn_detail_foryou1_pc_per, .newsrec-dcb-gb-container, [id^='zone-'], "
                       "[id^='placement-']", _VCC_PREFER),
    "tuoitre": _Rule(("div[data-role='content'], .detail-content",), ".detail-tab", _VCC_PREFER),
    "vietnamnet": _Rule(("#maincontent, .maincontent",), ".banner-advertisement, .vmcadszone",
                        _DEFAULT_PREFER),
    "vnexpress": _Rule(("article.fck_detail",), "", ("data-src", "src", "data-desktop-src")),
}

_CAPTION_SEL = ("figcaption, .PhotoCMS_Caption, td.caption, tr.alt_imgEditor, .desc_cation, .fig-caption, "
                "p.Image")
_BLOCK_NAMES = ("figure", "table")
_BLOCK_CLASSES = ("item_slide_show", "VCSortableInPreviewMode")
_BAD_URL = re.compile(r"(?:\.svg(?:$|[?#])|google_news_icon|noimage|no-image|placeholder|blank\.gif|"
                      r"/icons?/|[/_-]icon[s]?[._-]|[/_-]logo[s]?[._/-]|avatar)", re.IGNORECASE)
_SMALL_ZOOM = re.compile(r"/zoom/(\d+)_(\d+)/")           # Dân Trí: ảnh thu nhỏ cố định kích thước
_FILENAME_ALT = re.compile(r"^[\w .()\-–]+\.(?:jpe?g|png|webp|gif|avif|bmp|heic)$", re.IGNORECASE)
_ALT_SUFFIX = re.compile(r"(?:\s+[-–]\s*|\s*[-–]\s*Ảnh\s*)\d+\.?\s*$", re.IGNORECASE)
_WS = re.compile(r"\s+")


# ---------------------------------------------------------------------- chuẩn hoá
def _text(s: str | None) -> str | None:
    if not s:
        return None
    s = unicodedata.normalize("NFC", _WS.sub(" ", s.replace("\xa0", " "))).strip()
    return s or None


def _clean_alt(s: str | None) -> str | None:
    s = _text(s)
    if s is None or _FILENAME_ALT.match(s):
        return None
    return _text(_ALT_SUFFIX.sub("", s))


def normalize_url(raw: str | None, base_url: str | None = None) -> str | None:
    """URL ảnh dùng được hoặc None: bỏ data:, nối base, `//` → https, chỉ https, scheme + host viết thường (CHECK
    `url LIKE 'https://%'` của 012), mã hoá khoảng trắng/ký tự ngoài ASCII (giữ nguyên %xx đã có, path và query)."""
    if not raw:
        return None
    u = raw.strip()
    if not u or u.lower().startswith(("data:", "javascript:", "blob:", "about:")):
        return None
    if u.startswith("//"):
        u = "https:" + u
    elif base_url:
        u = urljoin(base_url, u)
    u = quote(u, safe=":/?#[]@!$&'()*+,;=%~")
    parts = urlsplit(u)                       # urlsplit đã hạ scheme về chữ thường; host thì chưa
    if parts.scheme != "https" or not parts.netloc:
        return None
    if u.startswith("https://") and parts.netloc == parts.netloc.lower():
        return u                                  # đường thường gặp: giữ nguyên từng ký tự
    return urlunsplit(("https", parts.netloc.lower(), parts.path, parts.query, parts.fragment))


def _num(v: Any) -> int | None:
    m = re.match(r"^\s*(\d+)\s*(?:px)?\s*$", str(v or ""))
    return int(m.group(1)) if m else None


def _too_small(img: Tag, url: str) -> bool:
    for attr in ("width", "data-width", "w"):
        n = _num(img.get(attr))
        if n is not None and 0 < n < MIN_WIDTH:
            return True
    m = _SMALL_ZOOM.search(url)
    return bool(m and int(m.group(1)) < MIN_WIDTH)


def _bad(url: str) -> bool:
    return bool(_BAD_URL.search(urlsplit(url).path + "?" + urlsplit(url).query))


def _pick_url(img: Tag, prefer: tuple[str, ...], base_url: str | None) -> str | None:
    for attr in (*prefer, *_DEFAULT_PREFER):
        u = normalize_url(img.get(attr), base_url)
        if u:
            return u
    return None


def _file_key(url: str) -> str:
    """Khoá khử trùng lặp theo tên file (cùng ảnh ở bản thu nhỏ và bản gốc, hoặc thẻ <noscript>)."""
    return urlsplit(url).path.rsplit("/", 1)[-1].lower()


# ---------------------------------------------------------------------- chú thích
def _html_text(s: str | None) -> str | None:
    if not s:
        return None
    if "<" in s:
        s = BeautifulSoup(s, "html.parser").get_text(" ")
    return _text(s)


def _caption(img: Tag, stop: set[int]) -> str | None:
    for attr in ("data-caption", "cms-photo-caption"):
        c = _html_text(img.get(attr))
        if c:
            return c
    node = img.parent
    depth = 0
    while node is not None and id(node) not in stop and depth < 6:
        if node.name in _BLOCK_NAMES or any(c in (node.get("class") or []) for c in _BLOCK_CLASSES):
            for cap in node.select(_CAPTION_SEL):
                if cap.find("img") is None:
                    c = _text(cap.get_text(" "))
                    if c:
                        return c
            if node.name in _BLOCK_NAMES:
                return None
        node = node.parent
        depth += 1
    return None


# ---------------------------------------------------------------------- tách ảnh
def _containers(soup: BeautifulSoup, rule: _Rule) -> list[Tag]:
    found: list[Tag] = []
    for sel in rule.bodies:
        el = soup.select_one(sel)
        if el is not None and all(el is not f for f in found):
            found.append(el)
    # bỏ phần tử nằm trong phần tử khác đã chọn (tránh đếm ảnh hai lần)
    return [el for el in found
            if not any(other is not el and any(p is other for p in el.parents) for other in found)]


def extract_images(source: str, html: str, *, base_url: str | None = None) -> list[ArticleImage]:
    """Ảnh nội dung theo thứ tự xuất hiện (position 0..n-1). `html` là khung nội dung (Bronze) hoặc cả trang."""
    if not html:
        return []
    return _extract(source, BeautifulSoup(html, "html.parser"), base_url)


def _extract(source: str, soup: BeautifulSoup, base_url: str | None) -> list[ArticleImage]:
    """Như `extract_images` trên cây đã parse. SỬA cây (bỏ cây con nhiễu)."""
    rule = _RULES.get(source, _Rule((), "", _DEFAULT_PREFER))
    noise = _COMMON_NOISE + (", " + rule.noise if rule.noise else "")
    containers = _containers(soup, rule)
    if rule.bodies and not containers:
        # Báo có quy tắc mà không thấy thân bài (bố cục lạ, vd. Dân Trí "dt-…") → KHÔNG gom ảnh cả trang (lẫn ảnh bài
        # liên quan). Trang đầy đủ vẫn còn og:image / JSON-LD làm dự phòng (extract_page_images).
        return []
    roots: list[Tag | BeautifulSoup] = list(containers) or [soup]
    for root in roots:
        for el in root.select(noise):
            el.decompose()
    stop = {id(r) for r in roots}
    out: list[ArticleImage] = []
    seen_url: set[str] = set()
    seen_file: set[str] = set()
    for root in roots:
        for img in root.find_all("img"):
            url = _pick_url(img, rule.prefer, base_url)
            if url is None or _bad(url) or _too_small(img, url):
                continue
            key = _file_key(url)
            if url in seen_url or (key and key in seen_file):
                continue
            seen_url.add(url)
            if key:
                seen_file.add(key)
            out.append(ArticleImage(position=len(out), url=url, caption=_caption(img, stop),
                                    alt=_clean_alt(img.get("alt"))))
            if len(out) >= MAX_IMAGES:
                return out
    return out


def _content(source: str, soup: BeautifulSoup) -> BeautifulSoup:
    """Khung nội dung như automation/pipeline.py (hàm của crawler/ingest_<source>). Báo giữ cả trang
    (`extract_raw_html`) hoặc không import được crawler → chính `soup` (không parse lại: trang 300–600 KB)."""
    try:
        ingestor = import_module(f"crawler.ingest_{source}")
    except ImportError:
        return soup
    if hasattr(ingestor, "extract_raw_html"):
        return soup
    if hasattr(ingestor, "_extract_content_container"):
        el = ingestor._extract_content_container(soup)
    else:
        sel = getattr(ingestor, "ARTICLE_CONTENT_SELECTOR", None)
        el = soup.select_one(sel) if sel else None
    # parse lại khung (nhỏ) để selector thân bài khớp được cả chính phần tử gốc
    return BeautifulSoup(str(el), "html.parser") if el is not None else soup


def _ld_images(node: Any) -> list[str]:
    if isinstance(node, list):
        return [u for x in node for u in _ld_images(x)]
    if not isinstance(node, dict):
        return []
    out: list[str] = []
    if "@graph" in node:
        out += _ld_images(node["@graph"])
    img = node.get("image") or node.get("thumbnailUrl")
    for x in img if isinstance(img, list) else [img]:
        if isinstance(x, str):
            out.append(x)
        elif isinstance(x, dict) and isinstance(x.get("url"), str):
            out.append(x["url"])
    return out


def _meta_image(soup: BeautifulSoup, url: str | None) -> ArticleImage | None:
    cands: list[str] = []
    for sel in ("meta[property='og:image']", "meta[name='og:image']", "meta[property='og:image:url']",
                "meta[name='twitter:image']", "meta[itemprop='image']"):
        cands += [m.get("content") for m in soup.select(sel) if m.get("content")]
    for s in soup.select("script[type='application/ld+json']"):
        try:
            cands += _ld_images(json.loads(s.string or s.get_text() or ""))
        except (ValueError, TypeError):
            continue
    alt_tag = soup.select_one("meta[property='og:image:alt']")
    for raw in cands:
        u = normalize_url(raw, url)
        if u and not _bad(u):
            return ArticleImage(position=0, url=u, caption=None,
                                alt=_clean_alt(alt_tag.get("content") if alt_tag else None))
    return None


def extract_page_images(source: str, page_html: str, url: str | None) -> list[ArticleImage]:
    """Trang bài đầy đủ (hoặc Bronze): khung nội dung → ảnh nội dung; không có ảnh → og:image / JSON-LD."""
    if not page_html:
        return []
    soup = BeautifulSoup(page_html, "html.parser")
    meta = _meta_image(soup, url)            # đọc trước: `_extract` sửa cây (bỏ script)
    images = _extract(source, _content(source, soup), url)
    if images:
        return images
    return [meta] if meta else []
