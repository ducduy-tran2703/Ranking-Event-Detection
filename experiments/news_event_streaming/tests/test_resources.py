import sys

import pytest

from experiments.news_event_streaming.resources import run_measured

ALLOC = "import time; x = bytearray(300_000_000); x[::4096] = b'1' * len(x[::4096]); time.sleep(1.5)"


def test_ghi_ma_thoat_va_dinh_ram_cua_tien_trinh_con(tmp_path):
    pytest.importorskip("psutil")
    code, peak = run_measured([sys.executable, "-c", ALLOC], tmp_path, tmp_path / "log.txt")
    assert code == 0
    assert peak is not None and peak >= 250                       # MB: đã chạm vào ~300 MB


def test_khong_co_psutil_thi_van_chay_va_tra_none(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "psutil", None)             # import psutil → ImportError
    code, peak = run_measured([sys.executable, "-c", "print('ok')"], tmp_path, tmp_path / "log.txt")
    assert code == 0 and peak is None
    assert "ok" in (tmp_path / "log.txt").read_text(encoding="utf-8")


def test_ma_thoat_loi_duoc_tra_ve(tmp_path):
    code, _ = run_measured([sys.executable, "-c", "raise SystemExit(3)"], tmp_path, tmp_path / "log.txt")
    assert code == 3
