"""Đo tài nguyên của một lần phát lại chạy trong tiến trình con: mã thoát + đỉnh RAM (MB).

Đỉnh RAM là của CẢ tiến trình (Python, mô hình nếu phải nạp, dữ liệu, trạng thái phương pháp) — số thô để so các phương
pháp chạy cùng điều kiện, không phải bộ nhớ riêng của thuật toán. Tính trên CÂY tiến trình: trên Windows
`.venv/Scripts/python.exe` của uv là trình khởi chạy, trình thông dịch thật là tiến trình CON. Mỗi tiến trình lấy đỉnh
riêng (Windows: `peak_wset` do hệ điều hành giữ, không lỡ đỉnh giữa hai lần hỏi; nơi khác: RSS lớn nhất qua các lần hỏi)
rồi cộng lại — chặn trên của đỉnh đồng thời, sát thực tế vì trình khởi chạy chỉ vài MB. Thiếu psutil (không nằm trong nhóm phụ thuộc của dự án,
chạy bằng `uv run --with psutil`) thì vẫn chạy, đỉnh RAM = None.
"""
from __future__ import annotations

import subprocess
from pathlib import Path


def run_measured(cmd: list[str], cwd: Path, log_path: Path, interval: float = 0.25) -> tuple[int, float | None]:
    try:
        import psutil
    except ImportError:
        psutil = None
    with open(log_path, "w", encoding="utf-8") as log:
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=log, stderr=subprocess.STDOUT)
        if psutil is None:
            return proc.wait(), None
        peaks: dict[int, int] = {}
        try:
            root = psutil.Process(proc.pid)
            while True:
                try:
                    tree = [root, *root.children(recursive=True)]
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    tree = []
                for p in tree:
                    try:
                        mi = p.memory_info()
                        peaks[p.pid] = max(peaks.get(p.pid, 0), getattr(mi, "peak_wset", 0) or mi.rss)
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                try:
                    code = proc.wait(timeout=interval)
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if proc.poll() is None:
                proc.kill()
        total = sum(peaks.values())
        return code, (round(total / 2**20, 1) if total else None)
