"""Browse saved replay snapshots with Streamlit from the repository root."""

from __future__ import annotations

import argparse
import os
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from functools import partial
from math import ceil
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from experiments.news_event_streaming.storage import DEFAULT_DB, Reader

ROOT = Path(__file__).resolve().parents[2]
VIETNAM = ZoneInfo("Asia/Ho_Chi_Minh")
METHODS = {"p1": "USTORY", "p2": "NewsLens", "p3": "DBSTREAM", "p4": "Cambi"}
STATUSES = {"active": "Active", "closed": "Closed", "all": "All"}
UNASSIGNED = {"pending": "Pending", "noise": "Algorithm noise", "expired": "Expired unassigned"}
PAGE_SIZE = 50


def local_time(value: str | datetime) -> datetime:
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(VIETNAM)


def display_time(value: str | datetime | None) -> str:
    return local_time(value).isoformat(sep=" ", timespec="seconds") if value else "—"


def cycle_label(cycle: dict) -> str:
    return f"#{cycle['cycle']} · {cycle['kind']} · {display_time(cycle['at'])}"


def run_label(run: dict) -> str:
    return f"{run['run_id']} · {run['status']} · {display_time(run['created_at'])}"


def method_label(method: str) -> str:
    return f"{method.upper()} · {METHODS[method]}"


def cluster_table(clusters: list[dict]) -> pd.DataFrame:
    return pd.DataFrame([
        {
            "Hạng": row["rank"],
            "Mã cụm": row["cluster_id"],
            "Tiêu đề đại diện": row["representative_title"],
            "Hotness": row["hotness_score"],
            "Số bài": row["article_count_total"],
            "Số nguồn": row["unique_sources"],
            "Tin mới nhất": display_time(row["last_published_at"]),
            "Trạng thái": STATUSES.get(row["status"], row["status"]),
        }
        for row in clusters
    ])


def article_url(value: str | None) -> str | None:
    if value:
        try:
            url = urlsplit(value)
            if url.scheme in {"http", "https"} and url.netloc:
                return value
        except ValueError:
            pass
    return None


def article_table(articles: list[dict], *, unassigned: bool = False) -> None:
    rows = []
    for row in sorted(articles, key=lambda row: (row["published_at"], row["article_id"]), reverse=True):
        article = {
            "Tiêu đề": row["title"],
            "Sapo": row["sapo"],
            "Nguồn": row["source"],
            "Đăng lúc": display_time(row["published_at"]),
            "URL": article_url(row["url"]),
            "Article ID": row["article_id"],
        }
        if unassigned:
            article["Trạng thái"] = UNASSIGNED[row["status"]]
            article["Xét lần cuối"] = display_time(row["last_review_at"])
        rows.append(article)
    st.dataframe(
        pd.DataFrame(rows),
        hide_index=True,
        column_config={
            "Tiêu đề": st.column_config.TextColumn(width="large"),
            "Sapo": st.column_config.TextColumn(width="large"),
            "URL": st.column_config.LinkColumn("Bài gốc", display_text="Mở bài"),
        },
    )


def snapshot_overview(cycle: dict) -> None:
    metrics = (
        ("Bài đã xử lý", f"{cycle['processed']:,}"),
        ("Bài mới", f"{cycle['new_articles']:,}"),
        ("Cụm active", f"{cycle['active_clusters']:,}"),
        ("Cụm mới", f"{cycle['new_clusters']:,}"),
        ("Cụm vừa đóng", f"{cycle['closed_clusters']:,}"),
        ("Pending / noise", f"{cycle['pending'] + cycle['noise']:,}"),
        ("Gộp / tách", f"{cycle['merges']} / {cycle['splits']}"),
        ("Thời gian xử lý", f"{cycle['elapsed_seconds']:.3f} s"),
    )
    for start in (0, 4):
        for column, (label, value) in zip(st.columns(4), metrics[start:start + 4]):
            column.metric(label, value)


def snapshot_changes(db: Reader, run_id: str, cycle: int) -> None:
    with st.expander("Cụm mới, đóng, gộp và tách trong chu kỳ", on_change="rerun") as changes:
        if changes.open:
            lineage = db.lineage(run_id, cycle)
            if lineage:
                kinds = {"create": "Tạo mới", "close": "Đóng", "merge": "Gộp", "split": "Tách"}
                st.dataframe(
                    pd.DataFrame([
                        {
                            "Thay đổi": kinds.get(row["kind"], row["kind"]),
                            "Cụm nguồn": row["from_id"] if row["kind"] != "create" else "—",
                            "Cụm đích": row["to_id"] if row["kind"] != "close" else "—",
                        }
                        for row in lineage
                    ]),
                    hide_index=True,
                )
            else:
                st.info("Chu kỳ này không có thay đổi vòng đời hay liên kết cụm.")


def detail(db: Reader, run_id: str, cycle: int, cluster: dict) -> None:
    cluster_id = cluster["cluster_id"]
    st.subheader(f"Cụm {cluster_id}")
    st.caption("Tiêu đề của bài đại diện")
    st.text(cluster["representative_title"])

    hotness, count, sources = st.columns(3)
    hotness.metric("Hotness", f"{cluster['hotness_score']:.4f}")
    count.metric("Tổng số bài", f"{cluster['article_count_total']:,}")
    sources.metric("Số nguồn", f"{cluster['unique_sources']:,}")
    st.caption(
        f"Bài đầu {display_time(cluster['first_published_at'])} · "
        f"Bài mới nhất {display_time(cluster['last_published_at'])}"
    )

    members = db.members(run_id, cycle, cluster_id, include_body=False)
    history = db.hotness(run_id, cycle, cluster_id)
    news_chart, hotness_chart = st.columns(2)
    if members:
        counts = Counter(local_time(row["published_at"]).date() for row in members)
        days = pd.date_range(min(counts), max(counts), freq="D")
        timeline = pd.DataFrame({"Ngày": days, "Bài": [counts[day.date()] for day in days]})
        with news_chart:
            st.caption("Số bài theo ngày tại Việt Nam")
            st.bar_chart(timeline, x="Ngày", y="Bài", height=220)
    if history:
        times = pd.to_datetime(
            [row["at"] for row in history], format="ISO8601", utc=True,
        ).tz_convert(VIETNAM)
        chart = pd.DataFrame({
            "Chu kỳ": times.tz_localize(None),
            "Hotness": [row["hotness_score"] for row in history],
        })
        with hotness_chart:
            st.caption("Hotness đến chu kỳ đang xem, theo giờ Việt Nam")
            chart_fn = st.scatter_chart if len(history) == 1 else st.line_chart
            chart_fn(chart, x="Chu kỳ", y="Hotness", height=220)

    if members:
        st.subheader(f"Danh sách bài · {len(members):,}")
        article_table(members)
        titles = {row["article_id"]: row["title"] for row in members}
        choice = st.selectbox(
            "Đọc nội dung bài", list(titles), index=None,
            format_func=titles.__getitem__, key=f"content-{run_id}-{cycle}-{cluster_id}",
        )
        if choice:
            with st.expander("Nội dung đầy đủ", expanded=True):
                st.text(db.article_body(run_id, choice) or "Bài này chưa có nội dung đầy đủ.")
    else:
        st.info("Chu kỳ này chưa có bài trong cụm.")


def csv_bytes(path: Path, run_id: str, cycle: int) -> bytes:
    with Reader(path) as db:
        return db.export_csv(run_id, cycle)


def browse_clusters(
    db: Reader, path: Path, run_id: str, cycle: dict,
    status: str, limit: int, search: str,
) -> None:
    number = cycle["cycle"]
    snapshot_overview(cycle)
    st.download_button(
        "Tải kết quả chu kỳ (CSV)",
        data=partial(csv_bytes, path, run_id, number),
        file_name=f"{run_id}-cycle-{number}.csv",
        mime="text/csv",
        on_click="ignore",
    )
    snapshot_changes(db, run_id, number)

    clusters = db.clusters(run_id, number, status=status, limit=limit, search=search)
    if not clusters:
        st.info("Không có cụm khớp bộ lọc ở chu kỳ này.")
        return

    st.subheader("Xếp hạng theo hotness")
    st.caption("Tiêu đề đại diện lấy từ bài báo trong cụm. Chọn một hàng để xem chi tiết.")
    chosen = st.dataframe(
        cluster_table(clusters),
        hide_index=True,
        height=min(420, 36 + 36 * len(clusters)),
        on_select="rerun",
        selection_mode="single-row",
        column_config={"Hotness": st.column_config.NumberColumn(format="%.4f")},
        key=f"ranking-{run_id}-{number}-{status}-{limit}-{search}",
    ).selection.rows
    detail(db, run_id, number, clusters[chosen[0] if chosen else 0])


def browse_unassigned(db: Reader, run_id: str, cycle: dict, search: str) -> None:
    status = st.radio("Trạng thái", list(UNASSIGNED), format_func=UNASSIGNED.__getitem__, horizontal=True)
    count = cycle[status]
    st.caption(f"{count:,} bài có trạng thái {UNASSIGNED[status]} trong chu kỳ")
    number = cycle["cycle"]
    if not count:
        return
    page = st.number_input(
        "Trang", min_value=1, max_value=ceil(count / PAGE_SIZE), value=1,
        key=f"unassigned-{run_id}-{number}-{status}-{search}",
    )
    rows = db.unassigned(
        run_id, number, status=status, limit=PAGE_SIZE, offset=(page - 1) * PAGE_SIZE, search=search,
    )
    if rows:
        article_table(rows, unassigned=True)
    else:
        st.info("Trang này không có bài khớp bộ lọc tìm kiếm.")


def compare_metrics(snapshot: dict | None) -> list[str]:
    if snapshot is None:
        return ["—"] * 8
    return [
        display_time(snapshot["at"]),
        f"{snapshot['active_clusters']:,}",
        f"{snapshot['new_clusters']:,}",
        f"{snapshot['pending'] + snapshot['noise']:,}",
        f"{snapshot['singletons']:,}",
        f"{snapshot['mean_cluster_size']:.2f}",
        f"{snapshot['max_cluster_size']:,}",
        f"{snapshot['elapsed_seconds']:.3f} s",
    ]


def compare(db: Reader, runs_by_method: dict, default_at: str | None, selected_run: str | None) -> None:
    default = local_time(default_at) if default_at else datetime.now(VIETNAM)
    text_time = st.text_input(
        "Mốc mô phỏng theo giờ Việt Nam", value=default.replace(tzinfo=None).isoformat(sep=" "),
        help="Nhập theo dạng YYYY-MM-DD HH:MM:SS.",
        key="compare-time",
    )
    try:
        cutoff = datetime.fromisoformat(text_time.strip())
        if cutoff.tzinfo is None:
            cutoff = cutoff.replace(tzinfo=VIETNAM)
        at = cutoff.astimezone(timezone.utc).isoformat()
    except (ValueError, OverflowError):
        st.warning("Nhập mốc mô phỏng theo dạng YYYY-MM-DD HH:MM:SS.")
        return

    chosen = {}
    for (method, runs), column in zip(runs_by_method.items(), st.columns(4)):
        by_id = {row["run_id"]: row for row in runs}
        ids = list(by_id)
        run_id = column.selectbox(
            f"Run {method.upper()}", ids,
            index=ids.index(selected_run) if selected_run in by_id else 0,
            format_func=lambda run_id, by_id=by_id: run_label(by_id[run_id]),
            disabled=not ids, placeholder="Chưa có run", key=f"compare-{method}",
        )
        chosen[method] = (run_id, db.cycle_at(run_id, at) if run_id else None)

    values = {"Chỉ số": [
        "Snapshot dùng", "Cụm active", "Cụm mới", "Pending / noise", "Singletons",
        "Kích thước cụm trung bình", "Cụm lớn nhất", "Thời gian xử lý",
    ]}
    for method, (_, snapshot) in chosen.items():
        values[method.upper()] = compare_metrics(snapshot)
    st.dataframe(pd.DataFrame(values), hide_index=True)

    st.subheader("Top 10 cụm active theo hotness")
    for method, (run_id, snapshot) in chosen.items():
        st.markdown(f"**{method_label(method)}**")
        if snapshot is None:
            st.info("Chưa có snapshot tại hoặc trước mốc này.")
            continue
        st.caption(cycle_label(snapshot))
        clusters = db.clusters(run_id, snapshot["cycle"], status="active", limit=10)
        if clusters:
            st.dataframe(cluster_table(clusters), hide_index=True)
        else:
            st.info("Snapshot này không có cụm active.")

    article_id = st.text_input("Tra article ID trong bốn phương pháp", key="compare-article").strip()
    if article_id:
        rows = []
        for method, (run_id, snapshot) in chosen.items():
            found = db.assignment(run_id, snapshot["cycle"], article_id) if snapshot else None
            status = found["status"] if found else None
            rows.append({
                "Phương pháp": method.upper(),
                "Snapshot dùng": display_time(snapshot["at"]) if snapshot else "—",
                "Cụm": found["cluster_id"] if found else None,
                "Trạng thái": UNASSIGNED.get(status, status) if status else "Chưa có bản ghi",
            })
        st.dataframe(pd.DataFrame(rows), hide_index=True)


def render_snapshot_browser(db: Reader, path: Path) -> None:
    runs = db.runs()
    if not runs:
        st.info("Chưa có run. Hãy chạy replay để tạo snapshot.")
        return
    runs_by_method = {method: [row for row in runs if row["method"] == method] for method in METHODS}
    first_method = next((method for method, rows in runs_by_method.items() if rows), "p1")
    run_id = cycle = None
    with st.sidebar:
        st.button("Làm mới snapshot")
        method = st.selectbox(
            "Phương pháp", list(METHODS), index=list(METHODS).index(first_method),
            format_func=method_label,
        )
        by_id = {row["run_id"]: row for row in runs_by_method[method]}
        if by_id:
            run_id = st.selectbox(
                "Run", list(by_id), format_func=lambda run_id: run_label(by_id[run_id]),
                key=f"run-{method}",
            )
            snapshots = {row["cycle"]: row for row in db.cycle_choices(run_id)}
            if snapshots:
                number = st.selectbox(
                    "Chu kỳ", sorted(snapshots, reverse=True), key=f"cycle-{run_id}",
                    format_func=lambda number: cycle_label(snapshots[number]),
                )
                cycle = db.cycle_info(run_id, number)
        status = st.selectbox("Trạng thái cụm", list(STATUSES), format_func=STATUSES.__getitem__)
        limit = st.number_input("Số cụm tối đa", min_value=1, max_value=2000, value=50)
        search = st.text_input("Tìm tiêu đề, từ khóa hoặc article ID", type="search").strip()

    if cycle is not None:
        st.caption(f"{method_label(method)} · {cycle_label(cycle)} · Giờ Việt Nam")
    clusters_tab, pending_tab, compare_tab = st.tabs(
        ["Cụm sự kiện", "Chưa gán", "Compare"], on_change="rerun", key="snapshot-tab",
    )
    if clusters_tab.open:
        with clusters_tab:
            if cycle is not None:
                browse_clusters(db, path, run_id, cycle, status, limit, search)
            else:
                st.info("Phương pháp hoặc run này chưa có snapshot.")
    if pending_tab.open:
        with pending_tab:
            if cycle is not None:
                browse_unassigned(db, run_id, cycle, search)
            else:
                st.info("Chọn run có snapshot để xem bài chưa gán.")
    if compare_tab.open:
        with compare_tab:
            compare(db, runs_by_method, cycle["at"] if cycle is not None else None, run_id)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=Path(os.environ.get("EVENTRANK_STREAM_DB", ROOT / DEFAULT_DB)))
    path = parser.parse_args(argv).db.resolve()

    st.set_page_config(page_title="Phân cụm sự kiện theo thời gian", layout="wide")
    st.title("Phân cụm sự kiện theo thời gian")
    if not path.is_file():
        st.info(f"Chưa có cơ sở dữ liệu replay tại {path}. Hãy chạy replay để tạo snapshot.")
        return
    try:
        with Reader(path) as db:
            render_snapshot_browser(db, path)
    except sqlite3.Error as error:
        st.error(f"Không đọc được kết quả replay tại {path}. {error}")


if __name__ == "__main__":
    main()
