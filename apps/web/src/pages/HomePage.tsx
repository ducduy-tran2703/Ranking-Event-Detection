import { useState, type CSSProperties, type FormEvent, type ReactNode } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";
import { useBookmarks, useCurrentUser, useToggleBookmark } from "../api/accountQueries";
import type { TrendItem, TrendTimes, Trending } from "../api/client";
import { ApiError } from "../api/client";
import { urlHour } from "../api/prefetch";
import { useEventStats, useEvents, useRunInfo, useTrendTimes, useTrending } from "../api/queries";
import { ArticleImage } from "../components/ArticleImage";
import { EventErrorBox } from "../components/EventBits";
import { IconBookmark, IconChevronLeft, IconChevronRight, IconSearch } from "../components/Icons";
import { Empty, ErrorBox, Loading } from "../components/Status";
import { ddmm, ddmmyyyy, fmtDec, fmtInt, fmtShort, fmtWeekday, vnClock } from "../lib/format";
import { eventHref, loginHref } from "../lib/routes";
import { useTitle } from "../lib/useTitle";
import { HOUR_MS, parseUrlTime, vnLocal } from "../lib/vntime";

const FIRST_RANKS = 10;

const padRank = (n: number) => String(n).padStart(2, "0");

function sinceLabel(item: TrendItem, t: string) {
  const f = vnClock(item.first_seen);
  return f.date === vnClock(t).date ? `từ ${f.hhmm}` : `từ ${f.ddmm} ${f.hhmm}`;
}

/** Trang chủ "Xu hướng" — giao diện báo chí gọn gàng cho bạn đọc; thông số kỹ thuật chỉ hiện cho quản trị viên. */
export function HomePage() {
  useTitle("Xu hướng");
  const { data: user } = useCurrentUser();
  const isAdmin = user?.role === "admin";
  const [params, setParams] = useSearchParams();
  const tParam = params.get("t");
  const parsed = tParam ? parseUrlTime(tParam) : NaN;
  const times = useTrendTimes();
  const run = useRunInfo();
  const lo = times.data ? Date.parse(times.data.dau) : NaN;
  const hi = times.data ? Date.parse(times.data.cuoi) + HOUR_MS - 1 : NaN;
  const invalid = !!tParam && !Number.isFinite(parsed);
  const outOfRange = Number.isFinite(parsed) && Number.isFinite(lo) && (parsed < lo || parsed > hi);
  const tSend = Number.isFinite(parsed) && !outOfRange ? vnLocal(parsed) : undefined;
  const trending = useTrending(tSend);
  const data = trending.data;
  const tIso = data?.t ?? (urlHour(tSend ?? null) ? `${urlHour(tSend ?? null)}:00+07:00` : undefined);
  const day = tIso ? vnClock(tIso).date : undefined;
  const stats = useEventStats(day);
  const outOf422 = trending.error instanceof ApiError && trending.error.status === 422;

  const goTo = (iso: string | null) => iso && setParams({ t: vnLocal(Date.parse(iso)) }, { replace: true });
  const nSources = run.data?.nguon_bao.length;
  const rangeText = times.data ? `${ddmmyyyy(vnClock(times.data.dau).date)} đến ${ddmmyyyy(vnClock(times.data.cuoi).date)}` : "";
  const dayStats = stats.data?.ngay;

  return (
    <div className="page">
      <section aria-labelledby="h-hero" className="ed-masthead">
        <div className="ed-masthead-main">
          <div className="ed-kicker">Bản tin tổng hợp · {nSources ?? 8} báo Việt Nam</div>
          <h1 id="h-hero">Tin nổi bật hôm nay</h1>
          <HeroSearch />
        </div>
        {data && (
          <HourControl
            data={data}
            times={times.data}
            hasParam={!!tParam}
            isAdmin={isAdmin}
            onGo={goTo}
            onPick={(t) => setParams({ t }, { replace: true })}
          />
        )}
      </section>

      {isAdmin && (dayStats || data) && (
        <div className="admin-panel-bar" role="note" data-testid="hero-stats">
          <span className="admin-chip">Quản trị</span>
          {day && dayStats && (
            <span className="tnum">
              Ngày {ddmm(day)}: <b>{fmtInt(dayStats.so_bai)}</b> bài · <b>{fmtInt(dayStats.so_su_kien_nhieu_bai)}</b> sự kiện ≥ 2 bài ·{" "}
              <b>{fmtInt(dayStats.so_bao)}</b> báo
            </span>
          )}
          <span data-testid="replay-chip">
            Phát lại pipeline · điểm độ nóng là công thức chưa đánh giá
          </span>
        </div>
      )}

      {(invalid || outOfRange) && (
        <p className="info-box small" role="status" data-testid="t-notice">
          {invalid ? <>Mốc giờ trên đường dẫn không hợp lệ (“{tParam!.slice(0, 40)}”)</>
            : <>Giờ {fmtShort(new Date(parsed).toISOString())} nằm ngoài khoảng có dữ liệu ({rangeText})</>}
          , đang hiện mốc mặc định.{" "}<Link to="/">Bỏ khỏi đường dẫn</Link>
        </p>
      )}

      {trending.isPending && <Loading lines={5} h={26} label="Đang tải bảng xu hướng…" />}
      {trending.error && (
        <>
          {outOf422
            ? <ErrorBox error={trending.error} title="Giờ này nằm ngoài khoảng có dữ liệu."
                        hint={rangeText ? `Bảng xu hướng có từ ${rangeText}.` : undefined} />
            : <EventErrorBox error={trending.error} onRetry={() => trending.refetch()} />}
          {tParam && <Link to="/" className="btn-ghost" style={{ alignSelf: "flex-start" }}>Về mốc mặc định</Link>}
        </>
      )}
      {data && data.items.length === 0 && (
        <Empty title="Chưa có tin nổi bật ở khung giờ này.">
          Thử chuyển sang khung giờ khác hoặc <Link to="/">về mốc mặc định</Link>.
        </Empty>
      )}
      {data && data.items.length > 0 && (
        <Board
          key={data.t}
          data={data}
          stale={trending.isPlaceholderData}
          isAdmin={isAdmin}
          aside={<Aside day={day} tIso={tIso} categories={stats.data?.chuyen_muc} />}
        />
      )}
      {data && data.items.length === 0 && <Aside day={day} tIso={tIso} categories={stats.data?.chuyen_muc} />}
      <JoinStrip />
    </div>
  );
}

function HeroSearch() {
  const navigate = useNavigate();
  const [q, setQ] = useState("");
  const submit = (e: FormEvent) => {
    e.preventDefault();
    navigate(q.trim() ? `/events?q=${encodeURIComponent(q.trim())}` : "/events");
  };
  return (
    <form className="searchbar" role="search" onSubmit={submit}>
      <IconSearch size={18} />
      <label htmlFor="q-hero" className="sr-only">Tìm sự kiện</label>
      <input
        id="q-hero"
        type="search"
        placeholder="Tìm sự kiện, nhân vật, địa danh…"
        value={q}
        onChange={(e) => setQ(e.target.value)}
      />
      <button type="submit" className="btn sm">Tìm</button>
    </form>
  );
}

/** Thanh chọn mốc giờ gọn gàng đặt ngay cạnh tiêu đề trang nhất. */
function HourControl({ data, times, hasParam, isAdmin, onGo, onPick }: {
  data: Trending; times?: TrendTimes; hasParam: boolean; isAdmin: boolean;
  onGo: (iso: string | null) => void; onPick: (t: string) => void;
}) {
  const c = vnClock(data.t);
  const [open, setOpen] = useState(false);
  const [dateErr, setDateErr] = useState<string | null>(null);
  const min = times ? vnClock(times.dau).date : undefined;
  const max = times ? vnClock(times.cuoi).date : undefined;
  const pickDate = (v: string) => {
    if (!v) return;
    if ((min && v < min) || (max && v > max)) {
      setDateErr(`Chỉ có dữ liệu từ ${ddmmyyyy(min!)} đến ${ddmmyyyy(max!)}.`);
      return;
    }
    setDateErr(null);
    onPick(`${v}T${String(c.hour).padStart(2, "0")}:00`);
  };
  return (
    <div className="ed-hour">
      <div className="ed-hour-row" role="group" aria-label="Chọn giờ">
        <button type="button" className="icon-btn sm" aria-label="Giờ trước" disabled={!data.t_truoc}
                onClick={() => onGo(data.t_truoc)}><IconChevronLeft size={18} /></button>
        <div className="ed-hour-val">
          <span key={c.hhmm} className="big tnum" aria-live="polite" data-testid="current-hour">{c.hhmm}</span>
          <span className="day">{fmtWeekday(data.t)}</span>
        </div>
        <button type="button" className="icon-btn sm" aria-label="Giờ sau" disabled={!data.t_sau}
                onClick={() => onGo(data.t_sau)}><IconChevronRight size={18} /></button>
      </div>
      <div className="inline" style={{ gap: 8, justifyContent: "flex-end" }}>
        <button type="button" className="btn-ghost sm" aria-expanded={open} aria-controls="chon-gio-khac"
                onClick={() => setOpen(!open)}>Chọn giờ</button>
        {(hasParam || isAdmin) && <Link to="/" className="link-btn">Mới nhất</Link>}
      </div>
      {open && times && (
        <div id="chon-gio-khac" className="filters drop">
          <label>
            Ngày
            <input type="date" value={c.date} min={min} max={max} aria-describedby="loi-ngay"
                   aria-invalid={!!dateErr} onChange={(e) => pickDate(e.target.value)} />
          </label>
          <label>
            Giờ
            <select value={c.hour} onChange={(e) => onPick(`${c.date}T${e.target.value.padStart(2, "0")}:00`)}>
              {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{String(h).padStart(2, "0")}:00</option>)}
            </select>
          </label>
          <span id="loi-ngay" className="field-error" role={dateErr ? "alert" : undefined} style={{ width: "100%" }}>{dateErr ?? ""}</span>
        </div>
      )}
    </div>
  );
}

/** Trang nhất: tin tiêu điểm (#01) lớn phía trên + danh sách sự kiện (#02–#10+) gọn gàng bên dưới. */
function Board({ data, stale, isAdmin, aside }: { data: Trending; stale: boolean; isAdmin: boolean; aside: ReactNode }) {
  const [all, setAll] = useState(false);
  const [lead, ...rest] = data.items;
  const shownRest = rest.slice(0, all ? rest.length : FIRST_RANKS - 1);
  const hidden = rest.length - shownRest.length;
  const day = vnClock(data.t).date;

  return (
    <div className="split" style={{ opacity: stale ? .6 : 1, transition: "opacity .2s" }} aria-busy={stale}>
      <section aria-labelledby="h-list" className="main">
        <h2 id="h-list" className="sr-only">Tin nổi bật lúc {vnClock(data.t).hhmm}</h2>

        {lead && <LeadStory item={lead} t={data.t} day={day} isAdmin={isAdmin} />}

        {shownRest.length > 0 && (
          <ol className="ed-list card tight" data-testid="rank-list" start={2}>
            {shownRest.map((it, i) => (
              <StoryRow key={it.event_id} item={it} index={i + 1} t={data.t} day={day} isAdmin={isAdmin} />
            ))}
          </ol>
        )}

        {rest.length > FIRST_RANKS - 1 && (
          <div className="loose">
            <button type="button" className="btn-ghost sm" aria-expanded={all} onClick={() => setAll(!all)}>
              {all ? "Thu gọn" : `Xem thêm ${hidden} sự kiện`}
            </button>
          </div>
        )}
      </section>
      <aside className="side">{aside}</aside>
    </div>
  );
}

function LeadStory({ item, t, day, isAdmin }: { item: TrendItem; t: string; day: string; isAdmin: boolean }) {
  const isNew = vnClock(item.first_seen).date === day;
  return (
    <article className={`ed-lead${item.image ? " has-img" : ""}`} data-testid="top-card">
      {item.image && (
        <Link to={eventHref(item.event_id)} className="ed-lead-media" tabIndex={-1} aria-hidden="true">
          <ArticleImage
            url={item.image.url}
            alt={item.image.alt}
            caption={item.image.caption}
            title={item.ten}
            eager
            decorative
          />
        </Link>
      )}
      <div className="ed-lead-body">
        <div className="inline" style={{ gap: 8 }}>
          <span className="ed-rank-badge" aria-label="Hạng 1">#01</span>
          {item.chuyen_muc_chinh && <span className="ed-kicker">{item.chuyen_muc_chinh}</span>}
          {isNew && <span className="tag new">Mới</span>}
        </div>
        <h3 className="ed-lead-title">
          <Link to={eventHref(item.event_id)}>{item.ten}</Link>
        </h3>
        <p className="ed-meta tnum">
          <b>{fmtInt(item.so_bai_den_t)}</b> bài · <b>{item.so_bao}</b> báo · cập nhật {sinceLabel(item, t)}
        </p>
        {isAdmin && (
          <div className="inline" style={{ gap: 6 }}>
            <span className="admin-chip tnum">Quản trị · Độ nóng {fmtDec(item.score)} · +{item.so_bai_3h}/3h</span>
          </div>
        )}
        <div className="ed-lead-actions">
          <Link to={eventHref(item.event_id)} className="btn sm">Xem diễn biến</Link>
          <SaveButton item={item} />
        </div>
      </div>
    </article>
  );
}

function StoryRow({ item, index, t, day, isAdmin }: {
  item: TrendItem; index: number; t: string; day: string; isAdmin: boolean;
}) {
  const isNew = vnClock(item.first_seen).date === day;
  return (
    <li className={`ed-row${item.image ? " has-img" : ""}`} style={{ "--i": index } as CSSProperties}>
      <span className="ed-rank tnum" aria-label={`Hạng ${item.hang}`}>{padRank(item.hang)}</span>
      <div className="ed-row-body">
        <div className="inline" style={{ gap: 8 }}>
          {item.chuyen_muc_chinh && <span className="ed-kicker">{item.chuyen_muc_chinh}</span>}
          {isNew && <span className="tag new">Mới</span>}
          {isAdmin && (
            <span className="admin-chip tnum">Độ nóng {fmtDec(item.score)} · +{item.so_bai_3h}/3h</span>
          )}
        </div>
        <h3 className="ed-row-title">
          <Link to={eventHref(item.event_id)}>{item.ten}</Link>
        </h3>
        <div className="ed-row-foot">
          <span className="ed-meta tnum">
            {fmtInt(item.so_bai_den_t)} bài · {item.so_bao} báo · {sinceLabel(item, t)}
          </span>
          <SaveButton item={item} compact />
        </div>
      </div>
      {item.image && (
        <Link to={eventHref(item.event_id)} className="ed-row-thumb" tabIndex={-1} aria-hidden="true">
          <ArticleImage
            url={item.image.url}
            alt={item.image.alt}
            caption={item.image.caption}
            title={item.ten}
            decorative
          />
        </Link>
      )}
    </li>
  );
}

function SaveButton({ item, compact = false }: { item: TrendItem; compact?: boolean }) {
  const { data: user } = useCurrentUser();
  const saved = useBookmarks();
  const toggle = useToggleBookmark();
  const navigate = useNavigate();
  const loc = useLocation();
  const isSaved = !!saved.data?.some((b) => b.event_id === item.event_id);
  const onSave = () => {
    if (!user) { navigate(loginHref(loc.pathname + loc.search)); return; }
    toggle.mutate({
      on: !isSaved,
      ev: {
        event_id: item.event_id, ten: item.ten, size: item.so_bai_den_t,
        n_sources: item.so_bao, chuyen_muc: item.chuyen_muc_chinh,
      },
    });
  };
  if (compact) {
    return (
      <button
        type="button"
        className={`ed-save-mini${user && isSaved ? " saved" : ""}`}
        onClick={onSave}
        aria-pressed={user ? isSaved : undefined}
        aria-label={user ? (isSaved ? "Bỏ lưu sự kiện" : "Lưu sự kiện") : "Đăng nhập để lưu sự kiện"}
        disabled={toggle.isPending}
      >
        <IconBookmark size={14} />
        <span>{user && isSaved ? "Đã lưu" : "Lưu"}</span>
      </button>
    );
  }
  return (
    <button
      type="button"
      className="btn-ghost sm"
      onClick={onSave}
      aria-pressed={user ? isSaved : undefined}
      disabled={toggle.isPending}
    >
      <IconBookmark size={16} /> {user ? (isSaved ? "Đã lưu" : "Lưu") : "Lưu tin"}
    </button>
  );
}

function Aside({ day, tIso, categories }: { day?: string; tIso?: string; categories?: { category: string; n: number }[] }) {
  const tLocal = tIso ? vnLocal(Date.parse(tIso)) : undefined;
  const fresh = useEvents(
    { sort: "first_seen", min_size: 2, first_from: `${day}T00:00`, first_to: tLocal, page_size: 5 },
    !!(day && tLocal),
  );
  return (
    <>
      <section aria-labelledby="h-new" className="side-sheet">
        <div className="ed-side-head">
          <h3 id="h-new">Mới xuất hiện {day ? `· ${ddmm(day)}` : ""}</h3>
        </div>
        {(fresh.isPending || !day) && <Loading lines={4} />}
        {fresh.error && <EventErrorBox error={fresh.error} onRetry={() => fresh.refetch()} />}
        {day && fresh.data && fresh.data.items.length === 0 && (
          <p className="muted small">Chưa có sự kiện mới trong ngày tính tới giờ đang xem.</p>
        )}
        {day && fresh.data && fresh.data.items.length > 0 && (
          <ul className="timeline-list" data-testid="fresh-list">
            {fresh.data.items.map((e) => (
              <li key={e.event_id}>
                <span className="time">{vnClock(e.first_seen).hhmm}</span>
                <Link to={eventHref(e.event_id)}>{e.ten}</Link>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section aria-labelledby="h-cat" className="side-sheet">
        <div className="ed-side-head">
          <h3 id="h-cat">Chuyên mục</h3>
          <Link to="/chuyen-muc" className="small">Tất cả</Link>
        </div>
        {!categories && <Loading lines={2} />}
        {categories && categories.length === 0 && <p className="muted small">Chưa có dữ liệu chuyên mục.</p>}
        {categories && (
          <div className="chips" style={{ marginTop: 10 }}>
            {categories.map((c) => (
              <Link key={c.category} to={`/events?category=${encodeURIComponent(c.category)}`} className="chip">{c.category}</Link>
            ))}
          </div>
        )}
      </section>
    </>
  );
}

function JoinStrip() {
  const { data: user, isPending } = useCurrentUser();
  if (isPending || user) return null;
  return (
    <section aria-labelledby="h-join" className="join">
      <div style={{ flex: "1 1 420px", minWidth: 0 }}>
        <h2 id="h-join">Theo dõi trọn vẹn diễn biến bạn quan tâm</h2>
        <p>Tạo tài khoản miễn phí để lưu sự kiện, theo dõi tin mới và đặt câu hỏi trực tiếp kèm trích dẫn từ báo gốc.</p>
      </div>
      <Link to="/register" className="btn">Tạo tài khoản miễn phí</Link>
    </section>
  );
}
