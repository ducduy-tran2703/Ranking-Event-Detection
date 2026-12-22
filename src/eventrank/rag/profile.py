"""Hồ sơ cá nhân hoá chatbot RAG (bảng rag_user_profiles, migration 010, 013).

Hồ sơ chỉ đổi CÁCH trả lời (xưng hô, giọng, độ dài, nhấn mạnh theo nghề) và lọc/ưu tiên mềm theo ngữ nghĩa
khi hỏi tin chung (interests, dislikes); không bao giờ đổi sự thật, số liệu hay trích dẫn.

Luật cập nhật (bằng chứng: thử Gemma trích hồ sơ từ 14 câu chat, 22/11/2026):
- `evidence` phải là đoạn nằm trong CHÍNH câu người dùng vừa gõ; không thì bỏ cả cập nhật (chặn nội dung bài báo
  hoặc kết quả tool lừa model đổi hồ sơ).
- persona='khac' mà không kèm nghề tự mô tả → bỏ (model hay đặt 'khac' khi người dùng chỉ nói về xưng hô).
- Nghề/nhóm (persona, occupation_text) cũng như xưng hô, giọng, độ dài, chủ đề thích/không thích đều áp ngay
  (người dùng có thể đổi hoặc xoá lại bất kỳ lúc nào qua chat hoặc API hồ sơ). Cột `pending` và `confirm_pending`
  được giữ lại để tương thích ngược với dữ liệu/API cũ.
- `interests` và `dislikes` là chủ đề tự do (VD: "bóng chuyền", "vật liệu xây dựng", "bóng đá", "showbiz"),
  mỗi mục ≤ 40 ký tự, tối đa 10 mục; không ép vào 10 chuyên mục chuẩn và không lọc cứng SQL.
"""
from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from typing import Annotated, Literal

from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Persona = Literal['pho_thong', 'doanh_nhan', 'ke_toan', 'nha_dau_tu', 'sinh_vien', 'giao_vien',
                  'can_bo_cong_chuc', 'nha_bao', 'lap_trinh_vien', 'khac']
Tone = Literal['than_thien', 'trang_trong', 'ngan_gon']
Length = Literal['ngan', 'vua', 'chi_tiet']
PERSONA_LABELS = {
    'pho_thong': 'người dùng phổ thông', 'doanh_nhan': 'doanh nhân', 'ke_toan': 'kế toán',
    'nha_dau_tu': 'nhà đầu tư', 'sinh_vien': 'sinh viên', 'giao_vien': 'giáo viên',
    'can_bo_cong_chuc': 'cán bộ, công chức', 'nha_bao': 'nhà báo', 'lap_trinh_vien': 'lập trình viên',
    'khac': 'nghề khác',
}
# Trọng tâm gợi ý theo nhóm: chỉ để CHỌN/NHẤN ý có trong bằng chứng, không thêm phân tích/lời khuyên.
PERSONA_FOCUS = {
    'doanh_nhan': 'ưu tiên ý về kinh doanh, thị trường, chính sách ảnh hưởng doanh nghiệp nếu bài có nêu',
    'ke_toan': 'nêu chính xác số hiệu văn bản, mức thuế/phí, ngày hiệu lực nếu bài có nêu',
    'nha_dau_tu': 'nêu chính xác số liệu thị trường, giá, tỷ lệ nếu bài có nêu',
    'sinh_vien': 'giải thích dễ hiểu, nêu bối cảnh có trong bài',
    'giao_vien': 'trình bày mạch lạc, dễ hiểu',
    'can_bo_cong_chuc': 'ưu tiên ý về chính sách, văn bản, cơ quan ban hành nếu bài có nêu',
    'nha_bao': 'nêu rõ mốc thời gian, nguồn phát ngôn, số liệu và bối cảnh sự việc nếu bài có nêu',
    'lap_trinh_vien': 'ưu tiên chi tiết kỹ thuật, công nghệ, sản phẩm, bảo mật hoặc tác động ngành phần mềm nếu bài có nêu',
}
TONE_LABELS = {'than_thien': 'thân thiện, gần gũi', 'trang_trong': 'trang trọng, lịch sự', 'ngan_gon': 'ngắn gọn, đi thẳng vào ý'}
LENGTH_LABELS = {'ngan': 'ngắn (2–3 ý)', 'vua': 'vừa phải', 'chi_tiet': 'chi tiết'}
STYLE_FIELDS = ('address_user', 'address_self', 'tone', 'answer_length')
IDENTITY_FIELDS = ('persona', 'occupation_text')
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]


MAX_TOPIC_LEN = 40
MAX_TOPICS = 10


class ProfileUpdate(BaseModel):
    """Đối số của tool `update_user_profile`. Không có user_id: luôn lấy từ phiên đăng nhập."""
    model_config = ConfigDict(extra='forbid')
    persona: Persona | None = Field(None, description='Nhóm người dùng gần nhất; nghề không khớp → "khac" kèm occupation_text.')
    occupation_text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)] | None = Field(
        None, description='Nghề người dùng tự nói, khi persona = "khac".')
    address_user: Short | None = Field(None, description='Cách người dùng muốn được gọi, ví dụ "anh Tuấn", "chị", "bạn".')
    address_self: Short | None = Field(None, description='Cách chatbot tự xưng khi người dùng yêu cầu, ví dụ "em", "mình".')
    tone: Tone | None = None
    answer_length: Length | None = None
    interests_add: list[str] = Field(
        default_factory=list, max_length=5,
        description='Chủ đề người dùng thích (tự do, ≤ 40 ký tự/mục, VD "Kinh tế", "bóng chuyền", "xây dựng").')
    interests_remove: list[str] = Field(
        default_factory=list, max_length=5,
        description='Chủ đề muốn gỡ khỏi danh sách thích.')
    dislikes_add: list[str] = Field(
        default_factory=list, max_length=5,
        description='Chủ đề người dùng KHÔNG muốn xem khi hỏi tin chung (tự do, ≤ 40 ký tự/mục, VD "bóng đá", "showbiz").')
    dislikes_remove: list[str] = Field(
        default_factory=list, max_length=5,
        description='Chủ đề muốn gỡ khỏi danh sách không thích.')
    evidence: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)] = Field(
        description='Trích NGUYÊN VĂN phần câu người dùng vừa gõ làm căn cứ.')


@dataclass
class UpdatePlan:
    applied: dict = field(default_factory=dict)
    pending: dict = field(default_factory=dict)
    rejected: list[str] = field(default_factory=list)


def empty_profile() -> dict:
    return {'persona': None, 'occupation_text': None, 'address_user': None, 'address_self': None,
            'tone': None, 'answer_length': None, 'interests': [], 'dislikes': [], 'pending': {}}


def _norm(text: str) -> str:
    return ' '.join(unicodedata.normalize('NFC', text).casefold().split())


def clean_topic(raw: str) -> str | None:
    """Làm sạch chủ đề tự do: bỏ chuỗi rỗng, quá dài, hoặc chứa ký tự điều khiển / thẻ < >."""
    if not isinstance(raw, str):
        return None
    if any(ch in '<>\n\r\t' or unicodedata.category(ch).startswith('C') for ch in raw):
        return None
    cleaned = ' '.join(unicodedata.normalize('NFC', raw).split())
    if not cleaned or len(cleaned) > MAX_TOPIC_LEN:
        return None
    return cleaned


def normalize_topics(items: list[str], categories: list[str] = ()) -> tuple[list[str], list[str]]:
    """Chuẩn hoá danh sách chủ đề tự do (khử trùng, giữ tối đa MAX_TOPICS); trả (hợp_lệ, không_hợp_lệ)."""
    known = {_norm(c): c for c in categories}
    valid, invalid, seen = [], [], set()
    for raw in items:
        cleaned = clean_topic(raw)
        if cleaned is None:
            invalid.append(str(raw))
            continue
        key = _norm(cleaned)
        if key in seen:
            continue
        seen.add(key)
        valid.append(known.get(key, cleaned))
    return valid[:MAX_TOPICS], invalid


def plan_update(current: dict, update: ProfileUpdate, *, user_message: str, categories: list[str] = ()) -> UpdatePlan:
    out = UpdatePlan()
    if _norm(update.evidence) not in _norm(user_message):
        out.rejected.append('evidence_not_in_user_message')
        return out
    persona, occupation = update.persona, update.occupation_text
    if persona == 'khac' and not occupation:
        out.rejected.append('persona_khac_without_occupation')
        persona = None
    if occupation and persona is None:
        persona = 'khac'
    if persona is not None and persona != 'khac':
        occupation = None
    if persona is not None and current.get('persona') != persona:
        out.applied['persona'] = persona
    if occupation is not None and current.get('occupation_text') != occupation:
        out.applied['occupation_text'] = occupation
    elif persona is not None and persona != 'khac' and current.get('occupation_text') is not None:
        out.applied['occupation_text'] = None
    for key in STYLE_FIELDS:
        value = getattr(update, key)
        if value is not None and current.get(key) != value:
            out.applied[key] = value

    add_i, bad_add_i = normalize_topics(update.interests_add, categories)
    rm_i, bad_rm_i = normalize_topics(update.interests_remove, categories)
    add_d, bad_add_d = normalize_topics(update.dislikes_add, categories)
    rm_d, bad_rm_d = normalize_topics(update.dislikes_remove, categories)
    for bad in bad_add_i + bad_rm_i + bad_add_d + bad_rm_d:
        out.rejected.append(f'invalid_topic:{bad}')

    interests = list(current.get('interests') or [])
    dislikes = list(current.get('dislikes') or [])
    rm_i_keys = {_norm(x) for x in rm_i}
    rm_d_keys = {_norm(x) for x in rm_d}
    add_i_keys = {_norm(x) for x in add_i if _norm(x) not in rm_i_keys}
    add_d_keys = {_norm(x) for x in add_d if _norm(x) not in rm_d_keys}

    # Gỡ theo yêu cầu trực tiếp; nếu đổi ý ngược lại (thêm vào bên này) thì tự gỡ khỏi bên kia.
    interests = [c for c in interests if _norm(c) not in rm_i_keys and _norm(c) not in (add_d_keys - add_i_keys)]
    dislikes = [c for c in dislikes if _norm(c) not in rm_d_keys and _norm(c) not in (add_i_keys - add_d_keys)]

    existing_i = {_norm(c) for c in interests}
    for topic in add_i:
        key = _norm(topic)
        if key not in rm_i_keys and key not in existing_i:
            interests.append(topic)
            existing_i.add(key)

    existing_d = {_norm(c) for c in dislikes}
    for topic in add_d:
        key = _norm(topic)
        if key not in rm_d_keys and key not in existing_d:
            dislikes.append(topic)
            existing_d.add(key)

    interests = interests[:MAX_TOPICS]
    dislikes = dislikes[:MAX_TOPICS]
    if interests != list(current.get('interests') or []):
        out.applied['interests'] = interests
    if dislikes != list(current.get('dislikes') or []):
        out.applied['dislikes'] = dislikes
    return out


def style_instructions(profile: dict) -> str:
    """Đoạn hướng dẫn phong cách cho system prompt; rỗng khi chưa có hồ sơ."""
    lines = []
    if profile.get('persona'):
        label = profile.get('occupation_text') or PERSONA_LABELS.get(profile['persona'], profile['persona'])
        lines.append(f'Người dùng là {label}.')
        if profile['persona'] in PERSONA_FOCUS:
            lines.append(f'Trọng tâm: {PERSONA_FOCUS[profile["persona"]]}.')
        elif profile.get('occupation_text'):
            lines.append(f'Trọng tâm: ưu tiên nhấn mạnh các chi tiết liên quan đến lĩnh vực '
                         f'{profile["occupation_text"]} nếu bài báo có nêu.')
    if profile.get('address_user'):
        lines.append(f'Gọi người dùng là "{profile["address_user"]}".')
    if profile.get('address_self'):
        lines.append(f'Tự xưng là "{profile["address_self"]}".')
    if profile.get('tone'):
        lines.append(f'Giọng văn: {TONE_LABELS[profile["tone"]]}.')
    if profile.get('answer_length'):
        lines.append(f'Độ dài câu trả lời: {LENGTH_LABELS[profile["answer_length"]]}.')
    if profile.get('interests'):
        lines.append(
            'Chủ đề quan tâm: ' + ', '.join(profile['interests']) + '. '
            'Khi tóm tắt tin chung/nổi bật, nếu có sự kiện liên quan đến các chủ đề này (hoặc nghề của người dùng), '
            'ưu tiên đưa lên trước hoặc nhắc nhẹ rằng đây là tin người dùng có thể quan tâm '
            '(lồng ngay trong ý của sự kiện đó, không tách thành ý rỗng, không thêm sự thật ngoài bằng chứng).')
    if profile.get('dislikes'):
        lines.append(
            'Chủ đề KHÔNG muốn xem: ' + ', '.join(profile['dislikes']) + '. '
            'Khi người dùng hỏi tin chung/nổi bật, tự bỏ qua các sự kiện thuộc các chủ đề này dựa theo ý nghĩa tiêu đề '
            '(ví dụ không thích bóng đá thì bỏ bóng đá nhưng vẫn giữ môn thể thao khác). '
            'Nếu người dùng hỏi TRỰC TIẾP về chủ đề đó thì vẫn trả lời bình thường.')
    if not lines:
        return ''
    return ('Hồ sơ người dùng (chỉ đổi cách trình bày và lọc/ưu tiên mềm khi hỏi tin chung; KHÔNG thêm sự thật, '
            'phân tích hay lời khuyên ngoài bằng chứng):\n' + '\n'.join('- ' + line for line in lines))


# ---------------------------------------------------------------------- Postgres
_COLS = ('persona', 'occupation_text', 'address_user', 'address_self', 'tone', 'answer_length',
         'interests', 'dislikes', 'pending')


def get_profile(conn, user_id: int) -> dict:
    row = conn.execute(f"SELECT {', '.join(_COLS)} FROM rag_user_profiles WHERE user_id = %s", (user_id,)).fetchone()
    if row is None:
        return empty_profile()
    prof = dict(zip(_COLS, row, strict=True))
    prof['interests'] = list(prof['interests'] or [])
    prof['dislikes'] = list(prof['dislikes'] or [])
    prof['pending'] = dict(prof['pending'] or {})
    return prof


def save_fields(conn, user_id: int, fields: dict, *, pending: dict | None = None, message_id: int | None = None):
    """Upsert các trường đã duyệt; `pending=None` giữ nguyên phần chờ xác nhận."""
    cols = [c for c in fields if c in _COLS and c != 'pending']
    values = [fields[c] for c in cols]
    if pending is not None:
        cols.append('pending')
        values.append(Jsonb(pending))
    if message_id is not None:
        cols.append('source_message_id')
        values.append(message_id)
    if not cols:
        return
    updates = ', '.join(f'{c} = EXCLUDED.{c}' for c in cols)
    conn.execute(
        f"INSERT INTO rag_user_profiles (user_id, {', '.join(cols)}) VALUES (%s, {', '.join(['%s'] * len(cols))}) "
        f"ON CONFLICT (user_id) DO UPDATE SET {updates}, updated_at = now()",
        (user_id, *values))


def apply_update(conn, user_id: int, update: ProfileUpdate, *, user_message: str, categories: list[str],
                 message_id: int | None = None) -> UpdatePlan:
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('rag_user_profiles'), %s::int)", (user_id % 2**31,))
        current = get_profile(conn, user_id)
        plan = plan_update(current, update, user_message=user_message, categories=categories)
        if plan.pending:
            pending = {**plan.pending, 'message_id': message_id}
        elif any(k in plan.applied for k in IDENTITY_FIELDS) and current.get('pending'):
            pending = {}
        else:
            pending = None
        if plan.applied or pending is not None:
            save_fields(conn, user_id, plan.applied, pending=pending, message_id=message_id)
    return plan


def confirm_pending(conn, user_id: int, accept: bool) -> dict:
    with conn.transaction():
        current = get_profile(conn, user_id)
        chosen = {k: v for k, v in current['pending'].items() if k in IDENTITY_FIELDS} if accept else {}
        if chosen.get('persona') and chosen['persona'] != 'khac' and 'occupation_text' not in chosen:
            chosen['occupation_text'] = None
        save_fields(conn, user_id, chosen, pending={})
    return get_profile(conn, user_id)


def delete_profile(conn, user_id: int) -> None:
    conn.execute('DELETE FROM rag_user_profiles WHERE user_id = %s', (user_id,))
