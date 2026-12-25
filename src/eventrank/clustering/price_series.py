"""Bản tin giá hằng ngày (vàng, bạc, USD, xăng dầu): mỗi loại, mỗi ngày một sự kiện.

Các bản tin này lặp lại gần như nguyên câu chữ từ ngày này sang ngày khác, nên embedding và TF-IDF đều kéo chúng về một cụm dài nhiều
ngày, lẫn cả vàng với USD. Quy ước nhãn của bộ thang12_0309 (README mục 4.1) là mỗi ngày một sự kiện. Ở đây nhận ra bản tin bằng TIÊU ĐỀ
và cho nó một khoá "<loại>_<YYYYMMDD>". Hai bài khác khoá không bao giờ chung cụm, và bài thường không chung cụm với bản tin giá (P★-agglo:
`group`; P★-sp: `kind`). Trong cùng khoá vẫn phải đạt ngưỡng tau, nên một bài nhận nhầm khó lẫn vào cụm giá.

Số đo (experiments/clustering_selection/price_series.py, thang12_0309): docs/ket-qua-thu-nghiem/tin_gia_hang_ngay.md.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Sequence
from datetime import date, datetime, timedelta, timezone

VN = timezone(timedelta(hours=7))
MIXED = "*"                              # sự kiện tạo trước khi có luật, lẫn nhiều loại hoặc nhiều ngày: không nhận thêm bài

_MOVE = r"tăng|giảm|đứng|đi ngang|lao dốc|bật|phục hồi|hồi phục|đồng/lượng|triệu đồng"
_SERIES = [(name, re.compile(rx)) for name, rx in (
    ("vang", rf"giá vàng|vàng (?:miếng|nhẫn)(?=.*(?:{_MOVE}))"),
    ("bac", r"giá bạc"),
    ("usd", r"giá usd|t[ỷỉ] giá (?:usd|trung tâm|hôm nay|ngân hàng)|đồng usd"),
    ("xang_dau", r"giá (?:xăng|dầu)"))]
# điểm tin nhiều chuyện, hoặc bài về việc khác có nhắc tới giá
_OTHER = re.compile(r"đọc nhanh|điểm tuần|điểm tin|bản tin|tin tức|đề xuất|thuế|chỉ số giá|\bcpi\b|cổ phiếu|chứng khoán|vn-index"
                    r"|kim cương|cao tốc")
# phân tích, dự báo dài hơn một ngày; bỏ qua nếu tiêu đề ghi rõ là bản tin của một ngày
_ANALYSIS = re.compile(r"vì sao|dự báo|câu chuyện|có nên|năm 20\d\d|nửa năm|nguyên nhân|kịch bản")
_DAILY = re.compile(r"hôm nay|chiều nay|tối nay|(?:sáng|trưa|chiều|tối|ngày)\s*\(?\d{1,2}[/.-]\d{1,2}(?!\d)")
_DATE = re.compile(r"(?<![\d/.,-])(\d{1,2})[/.-](\d{1,2})(?!\d|,\d)")


def _title_day(title: str, published: date) -> date:
    """Ngày ghi trong tiêu đề nếu lệch ngày đăng đúng một ngày (đăng tối hôm trước, hoặc quá nửa đêm); không thì ngày đăng."""
    for d, m in _DATE.findall(title):
        for near in (published, published + timedelta(days=1), published - timedelta(days=1)):
            if (near.day, near.month) == (int(d), int(m)):
                return near
    return published


def price_key(title: str | None, published_at: datetime) -> str | None:
    """"<loại nhắc tới đầu tiên>_<YYYYMMDD giờ VN>", None nếu không phải bản tin giá."""
    t = unicodedata.normalize("NFC", title or "").lower()
    hits = [(m.start(), name) for name, rx in _SERIES if (m := rx.search(t))]
    if not hits or _OTHER.search(t) or (_ANALYSIS.search(t) and not _DAILY.search(t)):
        return None
    return f"{min(hits)[1]}_{_title_day(t, published_at.astimezone(VN).date()):%Y%m%d}"


def cluster_key(keys: Sequence[str | None]) -> str | None:
    """Khoá của một sự kiện từ khoá các bài: khoá chiếm quá nửa; không có mà đa số là bản tin giá → MIXED; còn lại → None."""
    top, n = Counter(keys).most_common(1)[0]
    if 2 * n > len(keys):
        return top
    return MIXED if 2 * sum(k is not None for k in keys) > len(keys) else None


def day_of(key: str) -> date | None:
    return None if key == MIXED else date.fromisoformat(key.rsplit("_", 1)[1])
