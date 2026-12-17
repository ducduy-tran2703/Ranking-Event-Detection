"""Crawler bị tắt cứng giữa job (tắt máy, đóng terminal): khối `finally` của `run_source` không chạy, nên bài đã sạch không
được xuất ra jobs/<job>/clean_silver/ và không bao giờ vào Postgres — gặp thật với job b2d4c034… ngày 16/12/2026 (Tuổi Trẻ 564,
Nhân Dân 218 bài sạch chỉ nằm trên đĩa). Khi khởi động lại, job đó được đánh dấu "interrupted"; lúc ấy phải dựng lại file
xuất từ state để `import_pending` của job sau nạp vào DB."""
import json
from pathlib import Path

import pytest

from automation.config import Settings
from automation.job_manager import JobManager
from automation.storage import write_json

JOB = "dead-job"
STARTED = "2026-12-15T19:17:00+00:00"


class QuietManager(JobManager):
    def _loop(self):
        self.stop.wait()


@pytest.fixture
def root(tmp_path):
    return tmp_path


def _article(root: Path, source: str, key: str, status: str, updated_at: str, clean: bool = True) -> None:
    state_path = root / "state" / f"{source}.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {"last_discovery": None,
                                                                                               "articles": {}}
    state["articles"][key] = {"url": f"https://{source}.vn/{key}.htm", "category": "Thời sự", "status": status,
                              "attempts": 0, "updated_at": updated_at}
    write_json(state_path, state)
    if clean:
        write_json(root / "clean_silver" / source / f"{key}.json", {"article_id": key, "title": key})


def _start(root: Path, status: str = "running") -> JobManager:
    write_json(root / "jobs" / JOB / "job.json", {"id": JOB, "trigger": "schedule", "sources": ["tuoitre", "nhandan"],
                                                  "status": status, "created_at": STARTED, "started_at": STARTED,
                                                  "finished_at": None, "results": {}})
    manager = QuietManager(Settings(data_dir=root, scheduler_enabled=False))
    manager.start()
    manager.close()
    return manager


def _export(root: Path, source: str) -> list[str]:
    path = root / "jobs" / JOB / "clean_silver" / f"{source}.jsonl"
    return [json.loads(line)["article_id"] for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def test_job_chet_giua_chung_duoc_dung_lai_file_xuat_bai_sach(root):
    _article(root, "tuoitre", "sau1", "clean", "2026-12-15T20:00:00+00:00")
    _article(root, "tuoitre", "sau2", "clean", "2026-12-15T21:00:00+00:00")
    _article(root, "tuoitre", "truoc", "clean", "2026-12-15T10:00:00+00:00")      # job khác đã xuất
    _article(root, "tuoitre", "loai", "rejected", "2026-12-15T20:30:00+00:00", clean=False)
    _article(root, "nhandan", "nd1", "clean", "2026-12-15T22:00:00+00:00")

    _start(root)

    assert _export(root, "tuoitre") == ["sau1", "sau2"]
    assert _export(root, "nhandan") == ["nd1"]
    record = json.loads((root / "jobs" / JOB / "job.json").read_text(encoding="utf-8"))
    assert record["status"] == "interrupted"
    assert record["recovered"] == {"tuoitre": 2, "nhandan": 1}


def test_khong_ghi_de_file_xuat_da_co(root):
    """Báo đã xong trước khi job chết thì `finally` đã xuất (có thể đã nạp DB): giữ nguyên file đó."""
    _article(root, "tuoitre", "sau1", "clean", "2026-12-15T20:00:00+00:00")
    _article(root, "tuoitre", "sau2", "clean", "2026-12-15T21:00:00+00:00")
    done = root / "jobs" / JOB / "clean_silver" / "tuoitre.jsonl"
    write_json(root / "jobs" / JOB / "job.json", {})  # tạo thư mục
    done.parent.mkdir(parents=True, exist_ok=True)
    done.write_text(json.dumps({"article_id": "sau1"}) + "\n", encoding="utf-8")

    _start(root)

    assert _export(root, "tuoitre") == ["sau1"]


def test_bai_sach_thieu_file_thi_bo_qua(root):
    _article(root, "tuoitre", "mat_file", "clean", "2026-12-15T20:00:00+00:00", clean=False)
    _article(root, "tuoitre", "con_file", "clean", "2026-12-15T20:05:00+00:00")

    _start(root)

    assert _export(root, "tuoitre") == ["con_file"]


def test_job_da_ket_thuc_khong_dung_lai(root):
    _article(root, "tuoitre", "sau1", "clean", "2026-12-15T20:00:00+00:00")

    _start(root, status="partial")

    assert _export(root, "tuoitre") == []
