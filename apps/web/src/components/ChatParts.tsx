import { Fragment, useEffect, useMemo, useState } from "react";
import { Link } from "react-router";
import type { RagMessage, RagSource, RagStatus } from "../api/rag";
import { fmtDateTime, fmtShort } from "../lib/format";
import { eventHref } from "../lib/routes";
import { sourceName } from "../lib/sources";
import { IconLink, IconSpinner } from "./Icons";
import { SourceChip } from "./SourceBadge";

export const MAX_LEN = 2048;

/** Câu hỏi mẫu — mỗi câu kèm khoảng ngày có tin trong kho. */
export const EXAMPLES = [
  { q: "U23 Việt Nam thắng U23 Philippines với tỷ số bao nhiêu?", from: "2026-09-18", to: "2026-09-19" },
  { q: "Lượt về chung kết ASEAN Cup 2026 giữa Việt Nam và Thái Lan kết thúc ra sao?", from: "2026-08-25", to: "2026-08-27" },
  { q: "Lũ quét ở biên giới Nepal – Trung Quốc gây thiệt hại thế nào?", from: "2026-08-27", to: "2026-08-29" },
  { q: "U20 Việt Nam thua U20 Palestine như thế nào?", from: "2026-09-02", to: "2026-09-04" },
] as const;

export interface Filters { source: string; from: string; to: string }
export const NO_FILTERS: Filters = { source: "", from: "", to: "" };

export const fmtDate = (iso: string | null | undefined) => (iso ? iso.split("-").reverse().join("/") : "");

export function FilterRow({
  status, value, onChange, idPrefix = "chat",
}: { status?: RagStatus; value: Filters; onChange: (f: Filters) => void; idPrefix?: string }) {
  const s = status?.snapshot;
  return (
    <div className="chat-filters">
      <div className="field-group">
        <label htmlFor={`${idPrefix}-source`} className="small">Báo</label>
        <select id={`${idPrefix}-source`} className="field" value={value.source} onChange={(e) => onChange({ ...value, source: e.target.value })}>
          <option value="">Tất cả các báo</option>
          {(s?.sources ?? []).map((src) => <option key={src} value={src}>{sourceName(src)}</option>)}
        </select>
      </div>
      <div className="field-group">
        <label htmlFor={`${idPrefix}-from`} className="small">Từ ngày</label>
        <input id={`${idPrefix}-from`} type="date" className="field" value={value.from} min={s?.from_date ?? undefined}
               max={value.to || s?.to_date || undefined} onChange={(e) => onChange({ ...value, from: e.target.value })} />
      </div>
      <div className="field-group">
        <label htmlFor={`${idPrefix}-to`} className="small">Đến ngày</label>
        <input id={`${idPrefix}-to`} type="date" className="field" value={value.to} min={value.from || s?.from_date || undefined}
               max={s?.to_date ?? undefined} onChange={(e) => onChange({ ...value, to: e.target.value })} />
      </div>
      {(value.source || value.from || value.to) && (
        <button type="button" className="link-btn" onClick={() => onChange(NO_FILTERS)}>Bỏ lọc</button>
      )}
    </div>
  );
}

export function FilterSummary({ f, onClear }: { f: Filters; onClear: () => void }) {
  if (!f.source && !f.from && !f.to) return null;
  return (
    <span className="inline">
      <FilterTags source={f.source} from={f.from} to={f.to} />
      <button type="button" className="link-btn" onClick={onClear}>Bỏ lọc</button>
    </span>
  );
}

export function FilterTags({ source, from, to }: { source?: string | null; from?: string | null; to?: string | null }) {
  return (
    <>
      {source && <span className="tag outline">{sourceName(source)}</span>}
      {(from || to) && (
        <span className="tag outline">{from && to && from === to ? fmtDate(from) : `${fmtDate(from) || "…"} → ${fmtDate(to) || "…"}`}</span>
      )}
    </>
  );
}

export function UserBubble({ m }: { m: RagMessage }) {
  const f = m.filters;
  return (
    <div className="chat-bubble user">
      <p>{m.question}</p>
      {(f.source || f.date_from || f.date_to) && (
        <div className="inline chat-bubble-tags"><FilterTags source={f.source} from={f.date_from} to={f.date_to} /></div>
      )}
    </div>
  );
}

function Elapsed({ since }: { since: string }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => { const t = window.setInterval(() => setNow(Date.now()), 1000); return () => window.clearInterval(t); }, []);
  const s = Math.max(0, Math.round((now - new Date(since).getTime()) / 1000));
  return <span className="tnum">{Math.floor(s / 60)}:{String(s % 60).padStart(2, "0")}</span>;
}

export function AssistantBubble({
  m, onRetry, canRetry, onStop, stopping, isAdmin, scope = "page",
}: {
  m: RagMessage; onRetry: () => void; canRetry: boolean; onStop: () => void; stopping: boolean;
  isAdmin: boolean; scope?: string;
}) {
  const stopBtn = (
    <button type="button" className="link-btn chat-stop-link" onClick={onStop} disabled={stopping}>
      {stopping ? "Đang dừng…" : "Dừng câu hỏi này"}
    </button>
  );
  if (m.status === "queued") {
    return (
      <div className="chat-bubble bot pending" role="status">
        <p><IconSpinner className="spin" /> Đang xếp hàng{m.queue_position && m.queue_position > 1 ? ` — vị trí ${m.queue_position}` : "…"}</p>
        {stopBtn}
      </div>
    );
  }
  if (m.status === "running") {
    return (
      <div className="chat-bubble bot pending" role="status">
        <p><IconSpinner className="spin" /> Đang tìm trong kho tin và soạn câu trả lời… {m.started_at && <Elapsed since={m.started_at} />}</p>
        <p className="small muted">
          {isAdmin
            ? "Nếu mô hình vừa nghỉ, máy chủ cần khởi động GPU — lần đầu có thể mất vài phút. Bạn có thể rời trang và quay lại sau."
            : "Đang tổng hợp thông tin từ các bài báo — bạn có thể đóng khung chat và quay lại xem kết quả sau."}
        </p>
        {stopBtn}
      </div>
    );
  }
  if (m.status === "cancelled") {
    return (
      <div className="chat-bubble bot info">
        <p className="muted">Đã dừng câu hỏi này.</p>
        <button type="button" className="btn-ghost sm" disabled={!canRetry} onClick={onRetry}>Hỏi lại</button>
      </div>
    );
  }
  if (m.status === "failed" || m.status === "invalid_generation") {
    return (
      <div className="chat-bubble bot warn" role="alert">
        <p><strong>{m.status === "failed" ? "Chưa trả lời được." : "Câu trả lời không qua được bước kiểm trích dẫn nên đã bị loại."}</strong></p>
        <p className="small">{m.status === "failed" ? m.error : m.answer}</p>
        <button type="button" className="btn-ghost sm" disabled={!canRetry} onClick={onRetry}>Hỏi lại</button>
      </div>
    );
  }
  if (m.status === "insufficient_evidence" || m.status === "unsupported_query") {
    return (
      <div className="chat-bubble bot info">
        <p>{m.answer}</p>
        <p className="small muted">
          {m.status === "unsupported_query"
            ? "Hãy hỏi về nội dung một sự kiện cụ thể, kèm khoảng ngày nếu hỏi về tin gần đây."
            : "Thử nêu rõ hơn (tên người, địa điểm, sự kiện) hoặc mở rộng / thu hẹp khoảng ngày và báo."}
        </p>
        <Meta m={m} />
      </div>
    );
  }
  return (
    <div className="chat-bubble bot">
      <AnswerText text={m.answer ?? ""} mid={m.message_id} scope={scope} />
      {isAdmin && m.degraded && (
        <p className="small"><span className="tag warn">Quản trị · Chỉ dùng một nhánh tìm ({m.retrieval_mode === "bm25_only" ? "BM25" : "Qdrant"})</span></p>
      )}
      <Sources sources={m.sources} mid={m.message_id} scope={scope} />
      <Meta m={m} />
    </div>
  );
}

function Meta({ m }: { m: RagMessage }) {
  return (
    <p className="chat-meta small muted">
      {fmtShort(m.finished_at ?? m.created_at)}{m.seconds != null && ` · ${m.seconds.toLocaleString("vi-VN")} giây`}
    </p>
  );
}

const citeId = (scope: string, mid: number, n: number) => `nguon-${scope}-${mid}-${n}`;

function AnswerText({ text, mid, scope }: { text: string; mid: number; scope: string }) {
  const paras = useMemo(() => text.split(/\n{2,}/).map((p) => p.trim()).filter(Boolean), [text]);
  const jump = (n: number) => {
    const el = document.getElementById(citeId(scope, mid, n));
    el?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    el?.classList.add("flash");
    window.setTimeout(() => el?.classList.remove("flash"), 1200);
  };
  return (
    <div className="chat-answer">
      {paras.map((p, i) => (
        <p key={i}>
          {p.split(/(\[\d+\])/).map((part, j) => {
            const hit = /^\[(\d+)\]$/.exec(part);
            return hit ? (
              <button key={j} type="button" className="chat-cite" onClick={() => jump(Number(hit[1]))}
                      aria-label={`Xem nguồn ${hit[1]}`}>{hit[1]}</button>
            ) : <Fragment key={j}>{part}</Fragment>;
          })}
        </p>
      ))}
    </div>
  );
}

function Sources({ sources, mid, scope }: { sources: RagSource[]; mid: number; scope: string }) {
  if (!sources.length) return null;
  return (
    <div className="chat-sources">
      <h3 className="small muted chat-label">Nguồn ({sources.length})</h3>
      <ol>
        {sources.map((s) => (
          <li key={s.citation_id} id={citeId(scope, mid, s.citation_id)} className="chat-source">
            <span className="chat-source-n" aria-hidden="true">{s.citation_id}</span>
            <div className="chat-source-body">
              {s.kind === "data" || !s.url ? (
                <>
                  <span className="chat-source-title">{s.title}</span>
                  <div className="inline small muted"><span>Dữ liệu trong kho</span></div>
                </>
              ) : (
                <>
                  <a href={s.url} target="_blank" rel="noopener noreferrer" className="chat-source-title">
                    {s.title} <IconLink size={13} />
                  </a>
                  <div className="inline small muted">
                    {s.source && <SourceChip source={s.source} />}
                    <span>{fmtDateTime(s.published_at)}</span>
                    {s.event_id && <Link to={eventHref(s.event_id)}>Sự kiện: {s.event_name}</Link>}
                  </div>
                </>
              )}
              {s.quotes.map((q) => <blockquote key={q} className="chat-quote">“{q}”</blockquote>)}
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}
