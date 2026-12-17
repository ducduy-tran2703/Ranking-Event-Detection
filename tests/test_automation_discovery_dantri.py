"""Discovery Dân Trí theo sitemap ở định dạng mới (gặp thật 08/12/2026): tên file sitemap chữ thường
`sitemaps/article-YYYY-MM-DD.xml` (crawler chờ `Article-…`, nên không thấy sitemap nào và cho 0 bài), và mốc thời gian trong
URL dài 17 chữ số `YYYYMMDDhhmmss` + 3 số mili giây (crawler chờ 14 số, nên bỏ lọc ngày và tải cả tháng)."""
from datetime import datetime
from unittest.mock import Mock

import pytest

from automation.config import Settings
from automation.discovery import discover
from automation.scheduler import VN_TZ

NS = "http://www.sitemaps.org/schemas/sitemap/0.9"


def _index(*locs):
    return f'<sitemapindex xmlns="{NS}">' + "".join(f"<sitemap><loc>{u}</loc></sitemap>" for u in locs) + "</sitemapindex>"


def _urlset(*urls):
    return f'<urlset xmlns="{NS}">' + "".join(f"<url><loc>{u}</loc></url>" for u in urls) + "</urlset>"


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path, scheduler_enabled=False)


def test_doc_sitemap_ten_chu_thuong_va_loc_ngay_theo_moc_17_so(settings):
    index = _index("https://dantri.com.vn/sitemaps/article-2026-12-01.xml",
                   "https://dantri.com.vn/sitemaps/article-2026-11-01.xml",
                   "https://dantri.com.vn/sitemaps/category.xml")
    new = "https://dantri.com.vn/kinh-doanh/gia-xang-giam-20261205081128729.htm"
    old = "https://dantri.com.vn/kinh-doanh/tin-cu-20261202080000123.htm"
    politics = "https://dantri.com.vn/thoi-su/tin-chinh-tri-20261203130000001.htm"
    client = Mock()
    client.get.side_effect = [Mock(content=index.encode()), Mock(content=_urlset(new, old, politics).encode())]
    since = datetime(2026, 12, 3, 12, tzinfo=VN_TZ)

    result = list(discover("dantri", client, set(), since, settings))

    assert result == [(new, "Kinh Tế"), (politics, "Chính Trị")]
    # chỉ đọc sitemap của tháng chứa `since` (12/2026), không đọc tháng 11
    assert [c.args[0] for c in client.get.call_args_list][1:] == ["https://dantri.com.vn/sitemaps/article-2026-12-01.xml"]


def test_moc_17_so_sai_dinh_dang_thi_giu_bai(settings):
    """Mốc không đọc được (vd. tháng 13) thì giữ ứng viên, như với mốc 14 số."""
    index = _index("https://dantri.com.vn/sitemaps/article-2026-12-01.xml")
    odd = "https://dantri.com.vn/kinh-doanh/tin-20261305081128729.htm"
    client = Mock()
    client.get.side_effect = [Mock(content=index.encode()), Mock(content=_urlset(odd).encode())]
    since = datetime(2026, 12, 3, 12, tzinfo=VN_TZ)

    assert list(discover("dantri", client, set(), since, settings)) == [(odd, "Kinh Tế")]
