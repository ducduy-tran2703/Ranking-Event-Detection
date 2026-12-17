"""Lọc URL Dân Trí theo ngày đăng (mốc 17 chữ số trong URL, giờ Việt Nam) cho lượt cào bù một lần."""
import sys
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "Cluster"))
pytest.importorskip("automation")
from backfill_dantri import urls_in_window

PAIRS = [
    ["https://dantri.com.vn/thoi-su/a-20261202235959999.htm", "Chính Trị"],
    ["https://dantri.com.vn/the-thao/b-20261203000000001.htm", "Thể Thao"],
    ["https://dantri.com.vn/kinh-doanh/c-20261207235959000.htm", "Kinh Tế"],
    ["https://dantri.com.vn/the-gioi/d-20261208000000000.htm", "Thế Giới"],
    ["https://dantri.com.vn/video/khong-co-moc-gio.htm", "Văn Hóa"],
    ["https://dantri.com.vn/the-thao/b-20261203000000001.htm", "Thể Thao"],  # trùng
]


def test_giu_bai_trong_cua_so_ca_hai_dau():
    got = urls_in_window(PAIRS, date(2026, 12, 3), date(2026, 12, 7))
    assert [u for u, _ in got] == ["https://dantri.com.vn/the-thao/b-20261203000000001.htm",
                                   "https://dantri.com.vn/kinh-doanh/c-20261207235959000.htm"]


def test_giu_chuyen_muc_va_bo_url_trung():
    got = urls_in_window(PAIRS, date(2026, 12, 3), date(2026, 12, 3))
    assert got == [("https://dantri.com.vn/the-thao/b-20261203000000001.htm", "Thể Thao")]


def test_url_khong_co_moc_gio_bi_bo():
    assert urls_in_window(PAIRS[4:5], date(2020, 1, 1), date(2030, 1, 1)) == []


def test_tu_choi_cua_so_nguoc():
    with pytest.raises(ValueError):
        urls_in_window(PAIRS, date(2026, 12, 7), date(2026, 12, 3))
