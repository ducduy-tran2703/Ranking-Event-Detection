"""App duyệt tập test gom cụm (VIMS, tập vàng 14–15/09, bộ tháng 12/2026).

    uv run --group embed --with streamlit streamlit run Cluster/review_app.py

Mỗi tập test là một thư mục trong data/test_sets/ (dựng bằng Cluster/prepare_testsets.py). Mọi thao tác được LƯU NGAY vào
labels_reviewed.csv + review_log.csv của thư mục đó; labels.csv (đề xuất gốc) không bao giờ bị sửa. Quy tắc ranh giới
sự kiện: docs/huong-dan-gan-4-muc.md (R1–R6).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eventrank.evaluation import testset_review as tr

SETS = Path(os.environ.get("EVENTRANK_TEST_SETS", ROOT / "data/test_sets"))   # biến môi trường: chỉ để test
STATUS_LABEL = {"": "", "x": "loại", "u": "không chắc"}
NEWSWORTHY_LABEL = {"": "chưa chấm", "0": "0 · không phải sự kiện / tin định kỳ", "1": "1 · sự kiện thường",
                    "2": "2 · sự kiện quan trọng"}

st.set_page_config(page_title="Duyệt tập test gom cụm", layout="wide")


def _state(folder: Path) -> tr.State:
    key = f"state::{folder}"
    if key not in st.session_state:
        st.session_state[key] = tr.load(folder)
    return st.session_state[key]


def _label(s: tr.State, v: tr.ClusterView) -> str:
    title = s.articles[v.article_ids[0]].get("title", "")[:70]
    return f"{v.cluster_id} · {v.size} bài · {title}"


def _commit(s: tr.State, msg: str) -> None:
    tr.save(s)
    st.session_state["flash"] = msg
    st.rerun()


folders = sorted(p for p in SETS.glob("*") if (p / "articles.jsonl").is_file()) if SETS.is_dir() else []
if not folders:
    st.error("Chưa có tập test. Chạy: uv run --group embed python -X utf8 Cluster/prepare_testsets.py vims")
    st.stop()

with st.sidebar:
    folder = st.selectbox("Tập test", folders, format_func=lambda p: p.name)
    s = _state(folder)
    views = tr.clusters(s)
    multi = [v for v in views if v.size >= 2]
    done = sum(v.reviewed for v in multi)
    st.progress(done / max(1, len(multi)), text=f"Đã duyệt {done}/{len(multi)} cụm ≥ 2 bài")
    if s.rates_newsworthy:
        rated = sum(bool(v.newsworthy) for v in multi)
        st.progress(rated / max(1, len(multi)), text=f"Đã chấm mức đáng đưa tin {rated}/{len(multi)} cụm ≥ 2 bài")
    singles = [v for v in views if v.size == 1]
    ch = tr.change_vs_proposal(s)
    st.caption(f"{len(s.articles)} bài · {len(views)} cụm · {len(singles)} cụm 1 bài "
               f"({sum(v.reviewed for v in singles)} đã duyệt)\n\n"
               f"So với đề xuất: B-Cubed F1 {ch['f1']:.3f} · {ch['n_moved']} bài đã chuyển · {ch['n_excluded']} bài loại")
    only = st.radio("Hiện", ["Cụm ≥ 2 bài chưa duyệt", "Cụm ≥ 2 bài", "Bài lẻ chưa duyệt", "Mọi cụm"], index=0)
    query = st.text_input("Tìm trong tiêu đề", "")
    st.markdown("Tick ô **chọn** ở các bài cần sửa rồi bấm nút thao tác. Quy tắc R1–R6: `docs/huong-dan-gan-4-muc.md`.")

pool = {"Cụm ≥ 2 bài chưa duyệt": [v for v in multi if not v.reviewed], "Cụm ≥ 2 bài": multi,
        "Bài lẻ chưa duyệt": [v for v in singles if not v.reviewed], "Mọi cụm": views}[only]
if query:
    q = query.lower()
    pool = [v for v in pool if any(q in s.articles[a].get("title", "").lower() for a in v.article_ids)]
if "flash" in st.session_state:
    st.success(st.session_state.pop("flash"))
if not pool:
    st.info("Không còn cụm nào theo bộ lọc này.")
    st.stop()

idx_key = f"idx::{folder}"
st.session_state.setdefault(idx_key, 0)
st.session_state[idx_key] = min(st.session_state[idx_key], len(pool) - 1)
c1, c2, c3 = st.columns([1, 6, 1])
if c1.button("◀ Trước", width="stretch"):
    st.session_state[idx_key] = max(0, st.session_state[idx_key] - 1)
if c3.button("Sau ▶", width="stretch"):
    st.session_state[idx_key] = min(len(pool) - 1, st.session_state[idx_key] + 1)
cur = pool[st.session_state[idx_key]]
c2.markdown(f"### Cụm `{cur.cluster_id}` · {cur.size} bài · {st.session_state[idx_key] + 1}/{len(pool)}"
            + (" · ✅ đã duyệt" if cur.reviewed else ""))

rows = []
for aid in cur.article_ids:
    a = s.articles[aid]
    rows.append({"chọn": False, "giờ đăng": str(a.get("published_at", ""))[:16].replace("T", " "), "báo": a.get("source", ""),
                 "tiêu đề": a.get("title", ""), "sapo": (a.get("sapo") or "")[:220],
                 "trạng thái": STATUS_LABEL[s.status.get(aid, "")], "article_id": aid})
table = st.data_editor(pd.DataFrame(rows), hide_index=True, width="stretch", key=f"tbl::{folder}::{cur.cluster_id}",
                       disabled=["giờ đăng", "báo", "tiêu đề", "sapo", "trạng thái", "article_id"],
                       column_config={"article_id": None, "chọn": st.column_config.CheckboxColumn(width="small")})
picked = table.loc[table["chọn"], "article_id"].tolist()
with st.expander("Xem toàn văn / URL bài đã chọn"):
    for aid in picked:
        a = s.articles[aid]
        st.markdown(f"**{a.get('title', '')}** — {a.get('url', '')}")
        st.write((a.get("content_text") or a.get("sapo") or "")[:2500])

if s.rates_newsworthy and cur.size >= 2:
    choice = st.radio("Mức đáng đưa tin của cả cụm (chấm theo nội dung và tác động, KHÔNG theo số báo đưa)",
                      list(NEWSWORTHY_LABEL), index=list(NEWSWORTHY_LABEL).index(cur.newsworthy),
                      format_func=NEWSWORTHY_LABEL.get, horizontal=True, key=f"nw::{folder}::{cur.cluster_id}")
    if choice != cur.newsworthy:
        tr.set_newsworthy(s, cur.cluster_id, choice)
        _commit(s, f"Đã chấm {cur.cluster_id}: {NEWSWORTHY_LABEL[choice]}")

others = [v for v in views if v.cluster_id != cur.cluster_id]
st.markdown("#### Thao tác")
a1, a2, a3 = st.columns(3)
with a1:
    target = st.selectbox("Cụm đích (gõ để tìm)", others, format_func=lambda v: _label(s, v), index=None,
                          placeholder="Chọn cụm…", key=f"target::{folder}")
    if st.button("Chuyển bài đã chọn → cụm đích", disabled=not picked or target is None, width="stretch"):
        tr.move(s, picked, target.cluster_id)
        _commit(s, f"Đã chuyển {len(picked)} bài sang {target.cluster_id}")
    if st.button("Gộp CẢ cụm này → cụm đích", disabled=target is None, width="stretch"):
        tr.merge(s, cur.cluster_id, target.cluster_id)
        _commit(s, f"Đã gộp {cur.cluster_id} vào {target.cluster_id}")
with a2:
    if st.button("Tách bài đã chọn thành cụm mới", disabled=not picked, width="stretch"):
        cid = tr.new_cluster(s, picked)
        _commit(s, f"Đã tách {len(picked)} bài thành {cid}")
    if st.button("Đánh dấu LOẠI (bài tổng hợp nhiều tin)", disabled=not picked, width="stretch"):
        tr.set_status(s, picked, "x")
        _commit(s, f"Đã đánh dấu loại {len(picked)} bài")
    if st.button("Đánh dấu KHÔNG CHẮC", disabled=not picked, width="stretch"):
        tr.set_status(s, picked, "u")
        _commit(s, f"Đã đánh dấu không chắc {len(picked)} bài")
    if st.button("Bỏ đánh dấu", disabled=not picked, width="stretch"):
        tr.set_status(s, picked, "")
        _commit(s, "Đã bỏ đánh dấu")
with a3:
    if st.button("✅ Cụm này đúng — đã duyệt xong", type="primary", width="stretch"):
        tr.mark_reviewed(s, cur.cluster_id)
        _commit(s, f"Đã duyệt {cur.cluster_id}")
    if cur.reviewed and st.button("Bỏ trạng thái đã duyệt", width="stretch"):
        tr.mark_reviewed(s, cur.cluster_id, done=False)
        _commit(s, f"Bỏ duyệt {cur.cluster_id}")

st.markdown("#### Bài / cụm gần giống — xem để gộp hoặc kéo bài vào cụm đang xem")
st.caption("Độ giống = cosine TF-IDF (tiêu đề + sapo) lớn nhất với một bài trong cụm đang xem. Cố ý không dùng mô hình "
           "embedding đang được so sánh, để nhãn không thiên vị. Hạ ngưỡng nếu nghi còn sót.")
g1, g2 = st.columns(2)
min_sim = g1.slider("Ngưỡng độ giống", 0.05, 0.60, 0.15, 0.05, key=f"minsim::{folder}")
k = g2.slider("Số gợi ý tối đa", 5, 40, 15, 5, key=f"k::{folder}")
nbrs = tr.similar(s, cur.cluster_id, min_sim=min_sim, k=k)
if not nbrs:
    st.caption("Không có bài nào vượt ngưỡng.")
reviewed_ids = {v.cluster_id for v in views if v.reviewed}
for n in nbrs:
    a = s.articles[n.article_id]
    r1, r2, r3 = st.columns([8, 1.4, 1.6])
    tags = [f"`{n.cluster_id}` · {n.cluster_size} bài" + (" ✅" if n.cluster_id in reviewed_ids else ""),
            str(a.get("published_at", ""))[11:16], a.get("source", "")]
    if s.status.get(n.article_id):
        tags.append(STATUS_LABEL[s.status[n.article_id]].upper())
    r1.markdown(f"**{n.sim:.2f}** · {' · '.join(tags)}  \n{a.get('title', '')}")
    if a.get("sapo"):
        r1.caption(a["sapo"][:220])
    if r2.button("⇐ Kéo bài này", key=f"pull::{folder}::{cur.cluster_id}::{n.article_id}", width="stretch"):
        tr.move(s, [n.article_id], cur.cluster_id)
        _commit(s, f"Đã kéo 1 bài từ {n.cluster_id} vào {cur.cluster_id}")
    if n.cluster_size > 1 and r3.button(f"⇐ Gộp cả cụm ({n.cluster_size})", width="stretch",
                                        key=f"merge::{folder}::{cur.cluster_id}::{n.article_id}"):
        tr.merge(s, n.cluster_id, cur.cluster_id)
        _commit(s, f"Đã gộp {n.cluster_id} vào {cur.cluster_id}")
