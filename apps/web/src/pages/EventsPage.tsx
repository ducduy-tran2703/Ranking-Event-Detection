import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";
import { useCurrentUser } from "../api/accountQueries";
import type { EventQuery, EventSummary } from "../api/client";
import { useEventStats, useEvents, useRunInfo } from "../api/queries";
import { ArticleImage } from "../components/ArticleImage";
import { EventErrorBox, EventNotice, NameSourceBadge } from "../components/EventBits";
import { IconSearch } from "../components/Icons";
import { Pagination } from "../components/Pagination";
import { SourceChip } from "../components/SourceBadge";
import { Empty, Loading } from "../components/Status";
import { fmtInt, fmtShort } from "../lib/format";
import { eventHref } from "../lib/routes";
import { sourceName } from "../lib/sources";
import { useTitle } from "../lib/useTitle";
import { fmtScore } from "../lib/vntime";

const PAGE_SIZE = 20;
const SORTS = { hot: "Nổi bật", newest: "Mới cập nhật", first_seen: "Mới xuất hiện", size: "Nhiều bài nhất" } as const;
const SIZES = [1, 2, 3, 5, 10];

/** Danh sách + tìm kiếm + lọc sự kiện. Thông số kỹ thuật/pipeline chỉ hiển thị với quản trị viên. */
export function EventsPage() {
  const { data: user } = useCurrentUser();
  const isAdmin = user?.role === "admin";
  const [params, setParams] = useSearchParams();
  const get = (k: string) => params.get(k) ?? "";
  useTitle(get("q") ? `Tìm “${get("q")}”` : get("category") || "Sự kiện");
  const sort = (get("sort") in SORTS ? get("sort") : "hot") as keyof typeof SORTS;
  const minSize = Number(get("min_size") || "2") || 2;
  const page = Number(get("page") || "1") || 1;
  const [draft, setDraft] = useState(get("q"));
  useEffect(() => setDraft(params.get("q") ?? ""), [params]);
  const searchRef = useRef<HTMLInputElement>(null);
  useEffect(() => { if (params.get("tim") === "1") searchRef.current?.focus(); }, [params]);

  const run = useRunInfo();
  const stats = useEventStats();
  const query: EventQuery = { sort, min_size: minSize, page, page_size: PAGE_SIZE };
  for (const k of ["q", "source", "category", "date_from", "date_to"] as const) if (get(k)) query[k] = get(k);
  const events = useEvents(query);

  function update(next: Record<string, string>) {
    const merged = new URLSearchParams(params);
    for (const [k, v] of Object.entries(next)) {
      if (v) merged.set(k, v);
      else merged.delete(k);
    }
    merged.delete("page");
    merged.delete("tim");
    setParams(merged);
  }
  function goPage(p: number) {
    const merged = new URLSearchParams(params);
    merged.set("page", String(p));
    setParams(merged);
    window.scrollTo({ top: 0 });
  }
  const onSearch = (e: FormEvent) => { e.preventDefault(); update({ q: draft.trim() }); };
  const filtered = ["q", "source", "category", "date_from", "date_to", "min_size", "sort"].some((k) => get(k));

  return (
    <div className="page">
      <div className="page-head rise">
        <h1>Sự kiện{get("category") ? <> · {get("category")}</> : null}</h1>
        <p>Tổng hợp các sự kiện đang được nhiều báo cùng đưa tin.</p>
        {isAdmin && <EventNotice />}
      </div>

      <form className="searchbar" role="search" onSubmit={onSearch} style={{ maxWidth: "none" }}>
        <IconSearch />
        <label htmlFor="q-events" className="sr-only">Tìm sự kiện</label>
        <input
          id="q-events"
          ref={searchRef}
          type="search"
          value={draft}
          placeholder="Tìm sự kiện, nhân vật, địa danh…"
          onChange={(e) => setDraft(e.target.value)}
        />
        <button type="submit" className="btn">Tìm</button>
      </form>

      <div className="filters" role="group" aria-label="Bộ lọc">
        <label>
          Báo
          <select value={get("source")} onChange={(e) => update({ source: e.target.value })}>
            <option value="">Tất cả</option>
            {run.data?.nguon_bao.map((s) => <option key={s} value={s}>{sourceName(s)}</option>)}
          </select>
        </label>
        <label>
          Chuyên mục
          <select value={get("category")} onChange={(e) => update({ category: e.target.value })}>
            <option value="">Tất cả</option>
            {stats.data?.chuyen_muc.map((c) => <option key={c.category} value={c.category}>{c.category}</option>)}
            {get("category") && !stats.data?.chuyen_muc.some((c) => c.category === get("category")) &&
              <option value={get("category")}>{get("category")}</option>}
          </select>
        </label>
        <label>
          Từ ngày
          <input type="date" value={get("date_from")} onChange={(e) => update({ date_from: e.target.value })} />
        </label>
        <label>
          Đến ngày
          <input type="date" value={get("date_to")} onChange={(e) => update({ date_to: e.target.value })} />
        </label>
        {isAdmin && (
          <label>
            Kích thước
            <select value={minSize} onChange={(e) => update({ min_size: e.target.value === "2" ? "" : e.target.value })}>
              {SIZES.map((s) => <option key={s} value={s}>{s === 1 ? "Mọi sự kiện" : `≥ ${s} bài`}</option>)}
            </select>
          </label>
        )}
        <label>
          Sắp xếp
          <select value={sort} onChange={(e) => update({ sort: e.target.value === "hot" ? "" : e.target.value })}>
            {Object.entries(SORTS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
        </label>
        <button type="button" className="btn-ghost sm" disabled={!filtered} onClick={() => setParams({})}>Bỏ lọc</button>
      </div>

      {events.isPending && <Loading lines={6} h={60} label="Đang tải danh sách sự kiện…" />}
      {events.error && <EventErrorBox error={events.error} onRetry={() => events.refetch()} />}
      {events.data && (
        <>
          <p className="muted small tnum" aria-live="polite" data-testid="result-count">
            {fmtInt(events.data.total)} sự kiện
            {isAdmin && sort === "hot" && " · “Nổi bật” = tổng điểm xu hướng theo giờ (cả độ nóng lẫn độ bền)"}
          </p>
          {events.data.total === 0 && (
            <Empty title="Không tìm thấy sự kiện nào phù hợp.">
              Thử từ khoá khác hoặc bỏ bớt bộ lọc.
            </Empty>
          )}
          <ul className="event-list" style={{ opacity: events.isPlaceholderData ? .6 : 1 }}>
            {events.data.items.map((e, i) => <EventItem key={e.event_id} e={e} eager={i < 2} isAdmin={isAdmin} />)}
          </ul>
          <Pagination page={events.data.page} pageSize={events.data.page_size} total={events.data.total} onChange={goPage} />
        </>
      )}
    </div>
  );
}

function EventItem({ e, eager, isAdmin }: { e: EventSummary; eager: boolean; isAdmin: boolean }) {
  return (
    <li className={`event-item${e.image ? " has-img" : ""}`}>
      <div className="ev-body">
        <div className="inline" style={{ gap: 8 }}>
          {e.chuyen_muc_chinh && <span className="ed-kicker">{e.chuyen_muc_chinh}</span>}
          {isAdmin && <NameSourceBadge source={e.nguon_ten} />}
        </div>
        <Link to={eventHref(e.event_id)} className="title">{e.ten}</Link>
        <div className="meta tnum">
          <span><b>{fmtInt(e.size)}</b> bài · {e.n_sources} báo</span>
          <span>{fmtShort(e.first_seen)} – {fmtShort(e.last_seen)}</span>
          {isAdmin && e.tong_diem != null && (
            <span className="admin-chip">điểm {fmtScore(e.tong_diem)}</span>
          )}
          {isAdmin && e.so_gio_trong_top10 > 0 && (
            <span className="admin-chip">{e.so_gio_trong_top10}h top 10</span>
          )}
        </div>
        <div className="chips" style={{ gap: 6 }}>
          {e.sources.map((s) => <SourceChip key={s.source} source={s.source} n={s.n} />)}
        </div>
      </div>
      {e.image && (
        <Link to={eventHref(e.event_id)} className="ev-img" tabIndex={-1} aria-hidden="true">
          <ArticleImage
            url={e.image.url}
            alt={e.image.alt}
            caption={e.image.caption}
            title={e.ten}
            eager={eager}
            decorative
          />
        </Link>
      )}
    </li>
  );
}
