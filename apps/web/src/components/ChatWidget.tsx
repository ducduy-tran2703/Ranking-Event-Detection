import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { Link, useLocation } from "react-router";
import { useCurrentUser } from "../api/accountQueries";
import { isPending, type RagMessage } from "../api/rag";
import { useAsk, useCancel, useConversation, useConversations, useRagStatus } from "../api/ragQueries";
import { timeAgo } from "../lib/format";
import { loginHref } from "../lib/routes";
import {
  AssistantBubble, EXAMPLES, FilterRow, FilterSummary, MAX_LEN, NO_FILTERS, UserBubble, type Filters,
} from "./ChatParts";
import { IconChat, IconClose, IconExpand, IconSpinner } from "./Icons";
import { Loading, errorMessage } from "./Status";

export interface ChatPrompt {
  q?: string;
  source?: string;
  from?: string;
  to?: string;
}

const OPEN_EVENT = "eventrank:open-chat";

/** Mở bong bóng chat nổi ở góc dưới phải (có thể điền sẵn câu hỏi + bộ lọc ngày/báo). */
export function openChatWidget(prompt?: ChatPrompt) {
  window.dispatchEvent(new CustomEvent<ChatPrompt | undefined>(OPEN_EVENT, { detail: prompt }));
}

/** Bong bóng chat nổi góc dưới phải cho toàn bộ các trang công khai (tự ẩn khi đang ở trang /hoi-dap). */
export function ChatWidget() {
  const loc = useLocation();
  const [open, setOpen] = useState(false);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [draft, setDraft] = useState<ChatPrompt | null>(null);
  const [hasPending, setHasPending] = useState(false);
  const fabRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    const onOpen = (e: Event) => {
      const detail = (e as CustomEvent<ChatPrompt | undefined>).detail;
      setOpen(true);
      if (detail) {
        setActiveId(null);
        setDraft({ ...detail });
      }
    };
    window.addEventListener(OPEN_EVENT, onOpen);
    return () => window.removeEventListener(OPEN_EVENT, onOpen);
  }, []);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") {
        setOpen(false);
        fabRef.current?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open]);

  if (loc.pathname.startsWith("/hoi-dap")) return null;

  return (
    <>
      {activeId != null && !open && <PendingWatcher id={activeId} onPending={setHasPending} />}
      {open && (
        <ChatPopover
          activeId={activeId}
          setActiveId={setActiveId}
          draft={draft}
          onDraftConsumed={() => setDraft(null)}
          onPendingChange={setHasPending}
          onClose={() => { setOpen(false); fabRef.current?.focus(); }}
        />
      )}
      <button
        ref={fabRef}
        type="button"
        className={`chat-fab${open ? " open" : ""}${hasPending ? " busy" : ""}`}
        aria-label={open ? "Đóng hộp thoại hỏi đáp tin tức" : "Mở hộp thoại hỏi đáp tin tức"}
        aria-expanded={open}
        aria-controls="chat-widget-panel"
        onClick={() => setOpen((v) => !v)}
      >
        {open ? <IconClose size={22} /> : <IconChat size={23} />}
        {!open && <span className={`chat-fab-dot${hasPending ? " pulse" : ""}`} aria-hidden="true" />}
      </button>
    </>
  );
}

/** Theo dõi nhẹ trạng thái đang trả lời khi người dùng đóng bong bóng chat giữa chừng. */
function PendingWatcher({ id, onPending }: { id: number; onPending: (v: boolean) => void }) {
  const conv = useConversation(id);
  const busy = !!conv.data?.messages.some(isPending);
  useEffect(() => { onPending(busy); }, [busy, onPending]);
  return null;
}

function ChatPopover({
  activeId, setActiveId, draft, onDraftConsumed, onPendingChange, onClose,
}: {
  activeId: number | null;
  setActiveId: (id: number | null) => void;
  draft: ChatPrompt | null;
  onDraftConsumed: () => void;
  onPendingChange: (v: boolean) => void;
  onClose: () => void;
}) {
  const loc = useLocation();
  const { data: user, isPending: userPending } = useCurrentUser();
  const isAdmin = user?.role === "admin";
  const [showHistory, setShowHistory] = useState(false);

  return (
    <section
      id="chat-widget-panel"
      className="chat-popover"
      role="dialog"
      aria-label="Hỏi đáp tin tức"
    >
      <header className="chat-pop-head">
        <div className="chat-pop-title">
          <h2>Hỏi đáp tin tức</h2>
        </div>
        <div className="chat-pop-actions">
          {user && (
            <button
              type="button"
              className={`chat-pop-btn${showHistory ? " active" : ""}`}
              aria-expanded={showHistory}
              onClick={() => setShowHistory((v) => !v)}
            >
              Lịch sử
            </button>
          )}
          <Link
            to={activeId ? `/hoi-dap/${activeId}` : "/hoi-dap"}
            className="chat-pop-icon"
            title="Mở toàn trang"
            aria-label="Mở hỏi đáp toàn trang"
            onClick={onClose}
          >
            <IconExpand size={16} />
          </Link>
          <button
            type="button"
            className="chat-pop-icon"
            title="Đóng"
            aria-label="Đóng hộp thoại hỏi đáp"
            onClick={onClose}
          >
            <IconClose size={18} />
          </button>
        </div>
      </header>

      {userPending ? (
        <div className="chat-pop-body"><Loading lines={3} /></div>
      ) : !user ? (
        <div className="chat-pop-body">
          <div className="chat-pop-guest">
            <h3>Đăng nhập để đặt câu hỏi</h3>
            <p className="muted small">
              Đặt câu hỏi bằng tiếng Việt để tra cứu nhanh diễn biến sự kiện kèm trích dẫn trực tiếp từ báo gốc.
            </p>
            <div className="inline" style={{ marginTop: 12 }}>
              <Link to={loginHref(loc.pathname + loc.search)} className="btn sm" onClick={onClose}>Đăng nhập</Link>
              <Link to="/register" className="btn-ghost sm" onClick={onClose}>Tạo tài khoản</Link>
            </div>
          </div>
        </div>
      ) : (
        <>
          {showHistory && (
            <HistoryDrawer
              activeId={activeId}
              onPick={(id) => { setActiveId(id); setShowHistory(false); }}
            />
          )}
          <WidgetThread
            activeId={activeId}
            setActiveId={setActiveId}
            draft={draft}
            onDraftConsumed={onDraftConsumed}
            onPendingChange={onPendingChange}
            isAdmin={isAdmin}
          />
        </>
      )}
    </section>
  );
}

function HistoryDrawer({ activeId, onPick }: { activeId: number | null; onPick: (id: number | null) => void }) {
  const list = useConversations();
  const items = list.data ?? [];
  return (
    <div className="chat-pop-history">
      <button type="button" className="btn sm chat-new" onClick={() => onPick(null)}>+ Cuộc trò chuyện mới</button>
      {list.isPending ? <Loading lines={2} h={14} /> : list.error ? (
        <p className="small muted">{errorMessage(list.error)}</p>
      ) : items.length === 0 ? (
        <p className="small muted">Chưa có cuộc trò chuyện nào.</p>
      ) : (
        <ul className="chat-pop-hlist">
          {items.slice(0, 12).map((c) => (
            <li key={c.conversation_id}>
              <button
                type="button"
                className={c.conversation_id === activeId ? "active" : undefined}
                onClick={() => onPick(c.conversation_id)}
              >
                <span className="chat-conv-title">{c.title}</span>
                <span className="chat-conv-meta">{c.n_messages} câu · {timeAgo(c.updated_at)}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function WidgetThread({
  activeId, setActiveId, draft, onDraftConsumed, onPendingChange, isAdmin,
}: {
  activeId: number | null;
  setActiveId: (id: number | null) => void;
  draft: ChatPrompt | null;
  onDraftConsumed: () => void;
  onPendingChange: (v: boolean) => void;
  isAdmin: boolean;
}) {
  const statusQ = useRagStatus();
  const status = statusQ.data;
  const conv = useConversation(activeId);
  const ask = useAsk();
  const stop = useCancel();
  const [text, setText] = useState("");
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const [showFilters, setShowFilters] = useState(false);
  const threadEnd = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const messages = conv.data?.messages ?? [];
  const pending = messages.find(isPending);
  const waiting = !!pending;
  const lastKey = messages.map((m) => `${m.message_id}:${m.status}`).join(",");

  useEffect(() => { onPendingChange(waiting); }, [waiting, onPendingChange]);

  useEffect(() => {
    if (!draft) return;
    setText(draft.q ?? "");
    const nextF: Filters = { source: draft.source ?? "", from: draft.from ?? "", to: draft.to ?? "" };
    setFilters(nextF);
    setShowFilters(!!(nextF.source || nextF.from || nextF.to));
    onDraftConsumed();
    window.setTimeout(() => inputRef.current?.focus(), 40);
  }, [draft, onDraftConsumed]);

  useEffect(() => {
    threadEnd.current?.scrollIntoView({ block: "end", behavior: "smooth" });
  }, [lastKey]);

  const available = status ? status.available : true;
  const remaining = status?.daily_limit != null && status.used_today != null ? status.daily_limit - status.used_today : null;
  const blocked = !available || waiting || ask.isPending || remaining === 0;

  const submit = (question: string, f: Filters) => {
    const q = question.trim();
    if (!q || blocked) return;
    ask.mutate({
      question: q,
      conversation_id: activeId ?? undefined,
      source: f.source || undefined,
      date_from: f.from || undefined,
      date_to: f.to || undefined,
    }, {
      onSuccess: (msg) => {
        setText("");
        if (activeId == null) setActiveId(msg.conversation_id);
      },
    });
  };
  const onSubmit = (e: FormEvent) => { e.preventDefault(); submit(text, filters); };
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(text, filters); }
  };
  const retry = (m: RagMessage) => submit(m.question, {
    source: m.filters.source ?? "", from: m.filters.date_from ?? "", to: m.filters.date_to ?? "",
  });
  const cancel = () => { if (pending && !stop.isPending) stop.mutate(pending.message_id); };
  const pickExample = (ex: typeof EXAMPLES[number]) => {
    setText(ex.q);
    setFilters({ source: "", from: ex.from, to: ex.to });
    setShowFilters(true);
    inputRef.current?.focus();
  };

  return (
    <>
      <div className="chat-pop-body">
        {activeId == null ? (
          <div className="stack" style={{ gap: 12 }}>
            <p className="small muted">
              Đặt câu hỏi về bất kỳ sự kiện nào. Câu trả lời luôn kèm trích dẫn nguyên văn và liên kết tới bài báo gốc.
            </p>
            <div className="stack" style={{ gap: 6 }}>
              <span className="small muted" style={{ fontWeight: 700 }}>Gợi ý câu hỏi</span>
              {EXAMPLES.slice(0, 3).map((ex) => (
                <button key={ex.q} type="button" className="chat-pop-ex" onClick={() => pickExample(ex)}>
                  {ex.q}
                </button>
              ))}
            </div>
          </div>
        ) : conv.isPending ? (
          <Loading lines={3} />
        ) : conv.error ? (
          <div className="error-box" role="alert">
            <strong>Không mở được cuộc trò chuyện.</strong>
            <span className="detail">{errorMessage(conv.error)}</span>
            <button type="button" className="btn-ghost sm" onClick={() => setActiveId(null)}>Cuộc trò chuyện mới</button>
          </div>
        ) : (
          <ol className="chat-msgs chat-msgs-compact" aria-live="polite">
            {messages.map((m) => (
              <li key={m.message_id} className="chat-turn">
                <UserBubble m={m} />
                <AssistantBubble
                  m={m}
                  onRetry={() => retry(m)}
                  canRetry={!blocked}
                  onStop={cancel}
                  stopping={stop.isPending}
                  isAdmin={isAdmin}
                  scope="widget"
                />
              </li>
            ))}
          </ol>
        )}
        <div ref={threadEnd} />
      </div>

      <form className="chat-pop-composer" onSubmit={onSubmit} aria-label="Đặt câu hỏi">
        {!!statusQ.error && <p className="form-error" role="alert">{errorMessage(statusQ.error)}</p>}
        {status && !available && (
          <div className="chat-unavailable" role="status">
            <strong>Hỏi đáp tạm thời chưa sẵn sàng.</strong>
          </div>
        )}
        {showFilters && <FilterRow status={status} value={filters} onChange={setFilters} idPrefix="wchat" />}
        <div className="chat-pop-input">
          <label htmlFor="wchat-q" className="sr-only">Câu hỏi</label>
          <textarea
            id="wchat-q"
            ref={inputRef}
            rows={2}
            maxLength={MAX_LEN}
            value={text}
            disabled={!available}
            placeholder={waiting ? "Đang chờ câu trả lời…" : "Nhập câu hỏi về sự kiện tin tức…"}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={onKey}
          />
          {waiting ? (
            <button type="button" className="btn sm chat-stop" onClick={cancel} disabled={stop.isPending} aria-label="Dừng">
              {stop.isPending ? <IconSpinner className="spin" /> : <span className="chat-stop-icon" aria-hidden="true" />}
            </button>
          ) : (
            <button type="submit" className="btn sm" disabled={blocked || !text.trim()}>
              {ask.isPending ? <IconSpinner className="spin" /> : "Gửi"}
            </button>
          )}
        </div>
        <div className="chat-foot small muted">
          <button type="button" className="link-btn" aria-expanded={showFilters} onClick={() => setShowFilters(!showFilters)}>
            {showFilters ? "Ẩn bộ lọc" : "Lọc báo / ngày"}
          </button>
          {!showFilters && <FilterSummary f={filters} onClear={() => setFilters(NO_FILTERS)} />}
          <span className="chat-spacer" />
          {remaining != null && <span className="tnum">Còn {Math.max(remaining, 0)}/{status?.daily_limit} câu</span>}
        </div>
        {ask.error && <p className="form-error" role="alert">{errorMessage(ask.error)}</p>}
        {stop.error && <p className="form-error" role="alert">{errorMessage(stop.error)}</p>}
      </form>
    </>
  );
}
