"""Lõi duyệt tập test gom cụm (giao diện: Cluster/review_app.py, Streamlit).

Một tập test là một thư mục:
    articles.jsonl        article_id, title, sapo, source, published_at[, url, content_text]
    labels.csv            cluster_id, article_id[, status][, newsworthy]  — ĐỀ XUẤT gốc, không bao giờ bị ghi đè
    labels_reviewed.csv   bản đã duyệt (cluster_id, article_id, status, reviewed, newsworthy) — ghi bởi save()
    review_log.csv        nhật ký từng thao tác (time, action, article_id, from, to) — chỉ ghi thêm

status: "" (bình thường) | "x" (loại: bài tổng hợp nhiều tin, R-quy tắc loại) | "u" (không chắc).
newsworthy (mức đáng đưa tin của CẢ cụm, lặp ở mỗi dòng): "" chưa chấm | "0" không phải sự kiện/tin định kỳ |
"1" sự kiện thường | "2" sự kiện quan trọng — chấm theo nội dung, không theo số báo (docs/nghien-cuu-danh-gia-gom-cum.md).
Chỉ bật khi đề xuất có cột newsworthy (bộ tháng 12); gộp cụm giữ mức của cụm đích, cụm mới tách ra chưa chấm.
Bản đã duyệt có thì load() đọc bản đó; không thì đọc đề xuất. Bài có trong articles.jsonl mà thiếu nhãn → cụm 1 bài.
"""
from __future__ import annotations

import csv
import itertools
import json
import os
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

PROPOSAL, REVIEWED, LOG = "labels.csv", "labels_reviewed.csv", "review_log.csv"
STATUSES = {"", "x", "u"}
NEWSWORTHY = {"", "0", "1", "2"}


@dataclass
class State:
    root: Path
    articles: dict[str, dict]
    assign: dict[str, str]
    proposal: dict[str, str]
    status: dict[str, str] = field(default_factory=dict)
    reviewed_clusters: set[str] = field(default_factory=set)
    newsworthy: dict[str, str] = field(default_factory=dict)
    rates_newsworthy: bool = False
    log: list[tuple[str, str, str, str, str]] = field(default_factory=list)
    _saved_log: int = 0
    _index: tuple | None = field(default=None, repr=False, compare=False)   # (id bài, ma trận TF-IDF) — similar()


@dataclass(frozen=True)
class ClusterView:
    cluster_id: str
    size: int
    first: str
    article_ids: tuple[str, ...]
    reviewed: bool
    newsworthy: str = ""


def _read_labels(path: Path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def load(root: str | Path) -> State:
    root = Path(root)
    articles: dict[str, dict] = {}
    with open(root / "articles.jsonl", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                a = json.loads(line)
                a["source"] = str(a.get("source") or "").strip().lower()
                articles[str(a["article_id"])] = a
    proposal_rows = _read_labels(root / PROPOSAL)
    proposal = {r["article_id"]: r["cluster_id"] for r in proposal_rows}
    rows = _read_labels(root / REVIEWED) if (root / REVIEWED).is_file() else None
    current = {r["article_id"]: r["cluster_id"] for r in rows} if rows is not None else dict(proposal)
    unknown = sorted(set(proposal) - set(articles) | set(current) - set(articles))
    if unknown:
        raise ValueError(f"nhãn trỏ tới bài không có trong articles.jsonl: {', '.join(unknown[:5])}")
    s = State(root=root, articles=articles, assign=current, proposal=proposal)
    for aid in articles:                                       # bài thiếu nhãn → cụm 1 bài riêng
        if aid not in s.assign:
            s.assign[aid] = _fresh_id(s)
        s.proposal.setdefault(aid, s.assign[aid])
    s.status = {r["article_id"]: r["status"] for r in (rows if rows is not None else proposal_rows) if r.get("status")}
    if rows is not None:
        s.reviewed_clusters = {r["cluster_id"] for r in rows if r.get("reviewed") == "1"}
    s.rates_newsworthy = any("newsworthy" in r for r in proposal_rows)
    scored = rows if rows is not None and any("newsworthy" in r for r in rows) else proposal_rows  # bản duyệt cũ chưa có cột
    s.newsworthy = {r["cluster_id"]: r["newsworthy"] for r in scored if r.get("newsworthy")}
    return s


def _fresh_id(s: State) -> str:
    taken = set(s.assign.values()) | set(s.proposal.values()) | set(s.newsworthy)   # không tái dùng id còn mức cũ
    return next(c for c in (f"new-{n:04d}" for n in itertools.count(1)) if c not in taken)


def _members(s: State) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for aid, cid in s.assign.items():
        out.setdefault(cid, []).append(aid)
    return out


def _time(s: State, aid: str) -> str:
    return str(s.articles[aid].get("published_at") or "")


def clusters(s: State) -> list[ClusterView]:
    views = []
    for cid, mem in _members(s).items():
        mem = sorted(mem, key=lambda a: (_time(s, a), a))
        views.append(ClusterView(cid, len(mem), _time(s, mem[0]), tuple(mem), cid in s.reviewed_clusters,
                                 s.newsworthy.get(cid, "")))
    return sorted(views, key=lambda v: (v.first, v.cluster_id))


def _note(s: State, action: str, aid: str, old: str, new: str) -> None:
    s.log.append((datetime.now(UTC).isoformat(timespec="seconds"), action, aid, old, new))


def move(s: State, ids: list[str], target: str) -> None:
    if target not in set(s.assign.values()):
        raise KeyError(target)
    for aid in ids:
        old = s.assign[aid]
        if old != target:
            s.assign[aid] = target
            _note(s, "move", aid, old, target)


def new_cluster(s: State, ids: list[str]) -> str:
    cid = _fresh_id(s)
    for aid in ids:
        _note(s, "move", aid, s.assign[aid], cid)
        s.assign[aid] = cid
    return cid


def merge(s: State, src: str, dst: str) -> None:
    move(s, [a for a, c in s.assign.items() if c == src], dst)
    s.reviewed_clusters.discard(src)
    s.newsworthy.pop(src, None)


def set_status(s: State, ids: list[str], status: str) -> None:
    if status not in STATUSES:
        raise ValueError(f"status phải là một trong {sorted(STATUSES)}")
    for aid in ids:
        old = s.status.get(aid, "")
        if old == status:
            continue
        if status:
            s.status[aid] = status
        else:
            s.status.pop(aid, None)
        _note(s, "status", aid, old, status)


def set_newsworthy(s: State, cid: str, value: str) -> None:
    if value not in NEWSWORTHY:
        raise ValueError(f"newsworthy phải là một trong {sorted(NEWSWORTHY)}")
    if cid not in set(s.assign.values()):
        raise KeyError(cid)
    old = s.newsworthy.get(cid, "")
    if old == value:
        return
    if value:
        s.newsworthy[cid] = value
    else:
        s.newsworthy.pop(cid, None)
    _note(s, "newsworthy", "", f"{cid}:{old}", f"{cid}:{value}")


def mark_reviewed(s: State, cid: str, done: bool = True) -> None:
    (s.reviewed_clusters.add if done else s.reviewed_clusters.discard)(cid)
    _note(s, "reviewed" if done else "unreviewed", "", cid, "")


def save(s: State) -> None:
    """Ghi labels_reviewed.csv (qua file tạm rồi thay, không để file dở dang) và nối phần nhật ký chưa ghi."""
    tmp = s.root / (REVIEWED + ".tmp")
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cluster_id", "article_id", "status", "reviewed", "newsworthy"])
        for v in clusters(s):
            for aid in v.article_ids:
                w.writerow([v.cluster_id, aid, s.status.get(aid, ""), "1" if v.reviewed else "", v.newsworthy])
    os.replace(tmp, s.root / REVIEWED)
    new = s.log[s._saved_log:]
    if new:
        path = s.root / LOG
        first = not path.is_file()
        with open(path, "a", encoding="utf-8-sig" if first else "utf-8", newline="") as f:
            w = csv.writer(f)
            if first:
                w.writerow(["time", "action", "article_id", "from", "to"])
            w.writerows(new)
        s._saved_log = len(s.log)


def add_articles(root: str | Path, new: list[dict], cluster_of: dict[str, str],
                 status_of: dict[str, str] | None = None) -> int:
    """Bổ sung bài (vd. cào thêm một báo) vào tập đã có; trả về số bài thực sự thêm.

    Chỉ ghi nối: articles.jsonl và labels.csv (dòng đề xuất cũ không đổi). Nếu tập đã có bản duyệt, bài mới
    vào đúng cụm đề xuất trong bản duyệt, cụm nhận thêm bài bị bỏ dấu "đã duyệt" để người duyệt xem lại.
    status_of: trạng thái đề xuất ("x" | "u") cho bài mới, ghi vào cả đề xuất lẫn bản duyệt.
    Không gọi khi app duyệt đang mở tập này: app giữ trạng thái trong bộ nhớ và sẽ ghi đè.
    """
    root = Path(root)
    s = load(root)
    fresh = [a for a in new if str(a["article_id"]) not in s.articles]
    missing = [str(a["article_id"]) for a in fresh if str(a["article_id"]) not in cluster_of]
    if missing:
        raise ValueError(f"thiếu cụm đề xuất cho: {', '.join(missing[:5])}")
    status_of = status_of or {}
    if set(status_of.values()) - STATUSES:
        raise ValueError(f"status phải là một trong {sorted(STATUSES)}")
    if not fresh:
        return 0
    with open(root / "articles.jsonl", "a", encoding="utf-8") as f:
        f.writelines(json.dumps(a, ensure_ascii=False) + "\n" for a in fresh)
    with open(root / PROPOSAL, encoding="utf-8-sig", newline="") as f:
        header = next(csv.reader(f))
    with open(root / PROPOSAL, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=header, restval="", extrasaction="ignore")
        w.writerows({"cluster_id": cluster_of[str(a["article_id"])], "article_id": str(a["article_id"]),
                     "status": status_of.get(str(a["article_id"]), "")} for a in fresh)
    if (root / REVIEWED).is_file():
        s = load(root)                       # bài mới đang là cụm 1 bài new-NNNN (thiếu trong bản duyệt)
        for a in fresh:
            aid, cid = str(a["article_id"]), cluster_of[str(a["article_id"])]
            s.assign[aid] = cid
            s.reviewed_clusters.discard(cid)
            _note(s, "add", aid, "", cid)
            if status_of.get(aid):
                s.status[aid] = status_of[aid]
        save(s)
    return len(fresh)


@dataclass(frozen=True)
class Neighbor:
    article_id: str
    cluster_id: str
    cluster_size: int
    sim: float


def _tfidf(s: State) -> tuple:
    """TF-IDF từ đơn + cặp âm tiết trên tiêu đề + sapo, dựng một lần cho mỗi tập. Cố ý KHÔNG dùng mô hình embedding đang
    được so sánh: gợi ý của công cụ gán chỉ được dựa trên baseline (.claude/skills/eval-protocol), để nhãn không thiên vị."""
    if s._index is None:
        from sklearn.feature_extraction.text import TfidfVectorizer
        ids = list(s.articles)
        docs = [f"{s.articles[a].get('title') or ''} {s.articles[a].get('sapo') or ''}".lower() for a in ids]
        s._index = (ids, TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True).fit_transform(docs))
    return s._index


def similar(s: State, cid: str, min_sim: float = 0.2, k: int = 15) -> list[Neighbor]:
    """Bài NGOÀI cụm `cid` giống cụm nhất: độ giống = cosine TF-IDF lớn nhất với một bài bất kỳ trong cụm (liên kết đơn,
    để không bỏ sót bài chỉ giống một phần cụm). Giảm dần, chỉ lấy ≥ min_sim, tối đa k bài. Theo nhãn hiện tại."""
    members = _members(s)
    if cid not in members:
        raise KeyError(cid)
    ids, X = _tfidf(s)
    row = {a: i for i, a in enumerate(ids)}
    inside = [row[a] for a in members[cid]]
    sims = (X[inside] @ X.T).max(axis=0).toarray().ravel()
    out = [Neighbor(a, s.assign[a], len(members[s.assign[a]]), float(sims[row[a]]))
           for a in ids if s.assign[a] != cid and sims[row[a]] >= min_sim]
    return sorted(out, key=lambda n: (-n.sim, n.article_id))[:k]


def _bcubed(pred: dict[str, str], gold: dict[str, str]) -> tuple[float, float, float]:
    ids = list(gold)
    n_p, n_g = Counter(pred[a] for a in ids), Counter(gold[a] for a in ids)
    n_pg = Counter((pred[a], gold[a]) for a in ids)
    p = sum(n_pg[pred[a], gold[a]] / n_p[pred[a]] for a in ids) / len(ids)
    r = sum(n_pg[pred[a], gold[a]] / n_g[gold[a]] for a in ids) / len(ids)
    return p, r, (2 * p * r / (p + r) if p + r else 0.0)


def change_vs_proposal(s: State) -> dict:
    """Bản duyệt so với đề xuất (B-Cubed, đề xuất làm 'dự đoán'): đo người duyệt đã sửa bao nhiêu."""
    p, r, f = _bcubed(s.proposal, s.assign)
    groups: dict[str, Counter] = {}
    for a, c in s.assign.items():                              # cụm hiện tại chiếm đa số trong mỗi nhóm đề xuất
        groups.setdefault(s.proposal[a], Counter())[c] += 1
    majority = {g: cnt.most_common(1)[0][0] for g, cnt in groups.items()}
    moved = sum(1 for a, c in s.assign.items() if c != majority[s.proposal[a]])   # bài rời khỏi phần đa số của nhóm
    return {"precision": p, "recall": r, "f1": f, "n_moved": moved, "n_excluded": sum(v == "x" for v in s.status.values())}
