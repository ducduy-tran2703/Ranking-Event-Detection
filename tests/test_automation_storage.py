"""Ghi file nguyên tử của crawler (automation/storage.py) trên Windows: os.replace có thể ném PermissionError [WinError 5]
khi tiến trình khác (trình quét, trình theo dõi file) đang mở file đích — gặp thật khi cào bù 08/12/2026."""
import os

import pytest

from automation import storage


def _flaky_replace(fails, calls):
    real = os.replace

    def replace(src, dst):
        calls.append(dst)
        if len(calls) <= fails:
            raise PermissionError(5, "Access is denied")
        return real(src, dst)
    return replace


def test_thu_lai_khi_bi_windows_chan_tam_thoi(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(storage.os, "replace", _flaky_replace(2, calls))
    monkeypatch.setattr(storage.time, "sleep", lambda s: None)
    storage.write_json(tmp_path / "state.json", {"a": 1})
    assert storage.read_json(tmp_path / "state.json") == {"a": 1}
    assert len(calls) == 3                                   # lần đầu + 2 lần thử lại
    assert not list(tmp_path.glob("*.tmp"))                  # không để lại file tạm


def test_van_loi_sau_hai_lan_thu_lai_thi_nem_loi_va_giu_file_cu(tmp_path, monkeypatch):
    path = tmp_path / "state.json"
    storage.write_json(path, {"cu": True})
    calls = []
    monkeypatch.setattr(storage.os, "replace", _flaky_replace(99, calls))
    monkeypatch.setattr(storage.time, "sleep", lambda s: None)
    with pytest.raises(PermissionError):
        storage.write_json(path, {"moi": True})
    assert len(calls) == 3
    assert storage.read_json(path) == {"cu": True}
    assert not list(tmp_path.glob("*.tmp"))
