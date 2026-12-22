import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router";
import { useCurrentUser } from "../api/accountQueries";
import { isPending, type RagMessage, type RagStatus } from "../api/rag";
import { useAsk, useCancel, useConversation, useConversations, useDeleteConversation, useRagStatus } from "../api/ragQueries";
import {
  AssistantBubble, EXAMPLES, FilterRow, FilterSummary, MAX_LEN, NO_FILTERS, UserBubble, fmtDate, type Filters,
} from "../components/ChatParts";
import { ConfirmBox } from "../components/ConfirmBox";
import { IconClose, IconSpinner } from "../components/Icons";
import { Loading, errorMessage } from "../components/Status";
import { timeAgo } from "../lib/format";
import { loginHref } from "../lib/routes";

export function ChatPage() {
  const { conversationId } = useParams();
  const id = conversationId && /^\d+$/.test(conversationId) ? Number(conversationId) : null;
  const { data: user, isPending: userPending } = useCurrentUser();
  const isAdmin = user?.role === "admin";
  const status = useRagStatus();
  const loc = useLocation();

  useEffect(() => { document.title = "Hỏi đáp tin tức · EventRank"; }, []);

  if (userPending) return <div className="page"><Loading lines={4} /></div>;
  return (
    <div className="page chat-page">
      <div className="chat">
        {user && <ChatSidebar activeId={id} />}
        <section className="chat-main card" aria-label="Hỏi đáp">
          {!user ? (
            <div className="chat-thread guest">
              <Welcome status={status.data} isAdmin={isAdmin}>
                <div className="info-box">
                  <h2>Đăng nhập để đặt câu hỏi</h2>
                  <p className="muted">Đăng nhập để đặt câu hỏi và tra cứu nhanh diễn biến sự kiện kèm trích dẫn trực tiếp từ báo gốc.</p>
                  <div className="inline" style={{ marginTop: 10 }}>
                    <Link to={loginHref(loc.pathname + loc.search)} className="btn sm">Đăng nhập</Link>
                    <Link to="/register" className="btn-ghost sm">Tạo tài khoản</Link>
                  </div>
                </div>
              </Welcome>
            </div>
          ) : (
            <Conversation key={id ?? "moi"} id={id} status={status.data} statusError={status.error} isAdmin={isAdmin} />
          )}
        </section>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ danh sách cuộc trò chuyện
function ChatSidebar({ activeId }: { activeId: number | null }) {
  const list = useConversations();
  const del = useDeleteConversation();
  const navigate = useNavigate();
  const [confirm, setConfirm] = useState<number | null>(null);
  const items = list.data ?? [];
  const current = items.find((c) => c.conversation_id === activeId);

  const remove = (cid: number) => del.mutate(cid, {
    onSuccess: () => { setConfirm(null); if (cid === activeId) navigate("/hoi-dap"); },
  });

  const body = (
    <>
      <Link to="/hoi-dap" className="btn sm pill chat-new">+ Cuộc trò chuyện mới</Link>
      {list.isPending ? <Loading lines={3} h={14} /> : list.error ? (
        <p className="small muted" role="alert">{errorMessage(list.error)}</p>
      ) : items.length === 0 ? (
        <p className="small muted">Chưa có cuộc trò chuyện nào.</p>
      ) : (
        <ul className="chat-convs">
          {items.map((c) => (
            <li key={c.conversation_id} className={c.conversation_id === activeId ? "active" : undefined}>
              <Link to={`/hoi-dap/${c.conversation_id}`} aria-current={c.conversation_id === activeId ? "page" : undefined}>
                <span className="chat-conv-title">{c.title}</span>
                <span className="chat-conv-meta">
                  {c.last_status && isPending({ status: c.last_status }) && <IconSpinner size={12} className="spin" />}
                  {c.n_messages} câu · {timeAgo(c.updated_at)}
                </span>
              </Link>
              <button type="button" className="chat-conv-del" aria-label={`Xoá cuộc trò chuyện “${c.title}”`}
                      onClick={() => setConfirm(c.conversation_id)}><IconClose size={14} /></button>
              {confirm === c.conversation_id && (
                <ConfirmBox title="Xoá cuộc trò chuyện này?" confirmLabel="Xoá" busy={del.isPending}
                            onConfirm={() => remove(c.conversation_id)} onCancel={() => setConfirm(null)}>
                  Mọi câu hỏi và câu trả lời trong đó sẽ mất, không khôi phục được.
                </ConfirmBox>
              )}
            </li>
          ))}
        </ul>
      )}
    </>
  );
  return (
    <aside className="chat-side card" aria-label="Các cuộc trò chuyện">
      <div className="chat-side-desk stack">{body}</div>
      <details className="chat-side-mobile">
        <summary>{current ? current.title : "Các cuộc trò chuyện"} <span className="muted small">({items.length})</span></summary>
        <div className="stack" style={{ marginTop: 10 }}>{body}</div>
      </details>
    </aside>
  );
}

// ------------------------------------------------------------------ một cuộc trò chuyện
function Conversation({ id, status, statusError, isAdmin }: { id: number | null; status?: RagStatus; statusError: unknown; isAdmin: boolean }) {
  const conv = useConversation(id);
  const ask = useAsk();
  const stop = useCancel();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const [text, setText] = useState(() => params.get("q") ?? "");
  const [filters, setFilters] = useState<Filters>(() => ({
    source: params.get("source") ?? "", from: params.get("from") ?? "", to: params.get("to") ?? "",
  }));
  const [showFilters, setShowFilters] = useState(() => !!(params.get("from") || params.get("to") || params.get("source")));
  const threadEnd = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);

  const messages = conv.data?.messages ?? [];
  const pending = messages.find(isPending);
  const waiting = !!pending;
  const lastKey = messages.map((m) => `${m.message_id}:${m.status}`).join(",");

  useEffect(() => {
    if (params.has("q") || params.has("from") || params.has("to") || params.has("source")) setParams({}, { replace: true });
  }, []);
  useEffect(() => { threadEnd.current?.scrollIntoView({ block: "end", behavior: "smooth" }); }, [lastKey]);
  useEffect(() => {
    const last = messages[messages.length - 1];
    if (last && !text) setFilters({ source: last.filters.source ?? "", from: last.filters.date_from ?? "", to: last.filters.date_to ?? "" });
  }, [conv.data?.conversation.conversation_id]);

  const available = status ? status.available : true;
  const remaining = status?.daily_limit != null && status.used_today != null ? status.daily_limit - status.used_today : null;
  const blocked = !available || waiting || ask.isPending || remaining === 0;

  const submit = (question: string, f: Filters) => {
    const q = question.trim();
    if (!q || blocked) return;
    ask.mutate({
      question: q, conversation_id: id ?? undefined,
      source: f.source || undefined, date_from: f.from || undefined, date_to: f.to || undefined,
    }, {
      onSuccess: (msg) => {
        setText("");
        if (id == null) navigate(`/hoi-dap/${msg.conversation_id}`, { replace: true });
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
    input.current?.focus();
  };

  return (
    <>
      <div className="chat-thread">
        {id == null ? (
          <Welcome status={status} isAdmin={isAdmin}>
            <div className="stack">
              <h2 className="small muted chat-label">Thử hỏi</h2>
              <div className="chips">
                {EXAMPLES.map((ex) => (
                  <button key={ex.q} type="button" className="chip" onClick={() => pickExample(ex)}>{ex.q}</button>
                ))}
              </div>
            </div>
          </Welcome>
        ) : conv.isPending ? <Loading lines={4} /> : conv.error ? (
          <div className="error-box" role="alert">
            <strong>Không mở được cuộc trò chuyện.</strong>
            <span className="detail">{errorMessage(conv.error)}</span>
            <Link to="/hoi-dap" className="btn-ghost sm">Cuộc trò chuyện mới</Link>
          </div>
        ) : (
          <ol className="chat-msgs" aria-live="polite">
            {messages.map((m) => (
              <li key={m.message_id} className="chat-turn">
                <UserBubble m={m} />
                <AssistantBubble m={m} onRetry={() => retry(m)} canRetry={!blocked} onStop={cancel} stopping={stop.isPending} isAdmin={isAdmin} />
              </li>
            ))}
          </ol>
        )}
        <div ref={threadEnd} />
      </div>

      <form className="chat-composer" onSubmit={onSubmit} aria-label="Đặt câu hỏi">
        {!!statusError && <p className="form-error" role="alert">Không kiểm tra được trạng thái hỏi đáp: {errorMessage(statusError)}</p>}
        {status && !available && (
          <div className="chat-unavailable" role="status">
            <strong>Hỏi đáp tạm thời chưa dùng được.</strong>
            <ul>{status.problems.map((p) => <li key={p}>{p}</li>)}</ul>
          </div>
        )}
        {status && available && isAdmin && !!status.warnings?.length && (
          <p className="small muted" role="status">⚠ {status.warnings.join(" ")}</p>
        )}
        {showFilters && <FilterRow status={status} value={filters} onChange={setFilters} />}
        <div className="chat-input">
          <label htmlFor="chat-q" className="sr-only">Câu hỏi</label>
          <textarea id="chat-q" ref={input} rows={2} maxLength={MAX_LEN} value={text} disabled={!available}
                    placeholder={waiting ? "Đang chờ câu trả lời trước…" : "Hỏi về một sự kiện trong kho tin, ví dụ: diễn biến, kết quả, con số…"}
                    onChange={(e) => setText(e.target.value)} onKeyDown={onKey} />
          {waiting ? (
            <button type="button" className="btn pill chat-stop" onClick={cancel} disabled={stop.isPending}
                    aria-label="Dừng câu hỏi đang trả lời">
              {stop.isPending ? <IconSpinner className="spin" /> : <span className="chat-stop-icon" aria-hidden="true" />} Dừng
            </button>
          ) : (
            <button type="submit" className="btn" disabled={blocked || !text.trim()}>
              {ask.isPending ? <><IconSpinner className="spin" /> Đang gửi</> : "Gửi"}
            </button>
          )}
        </div>
        <div className="chat-foot small muted">
          <button type="button" className="link-btn" aria-expanded={showFilters} onClick={() => setShowFilters(!showFilters)}>
            {showFilters ? "Ẩn bộ lọc" : "Lọc theo báo / ngày"}
          </button>
          {!showFilters && <FilterSummary f={filters} onClear={() => setFilters(NO_FILTERS)} />}
          <span className="chat-spacer" />
          {remaining != null && <span>Còn {Math.max(remaining, 0)}/{status?.daily_limit} câu trong 24 giờ</span>}
          <span className="hide-sm">Enter để gửi · Shift+Enter xuống dòng</span>
        </div>
        {ask.error && <p className="form-error" role="alert">{errorMessage(ask.error)}</p>}
        {stop.error && <p className="form-error" role="alert">{errorMessage(stop.error)}</p>}
      </form>
    </>
  );
}

function Welcome({ status, isAdmin, children }: { status?: RagStatus; isAdmin: boolean; children?: ReactNode }) {
  const s = status?.snapshot;
  return (
    <div className="chat-welcome">
      <h1>Hỏi đáp tin tức</h1>
      <p className="muted">
        Đặt câu hỏi bằng tiếng Việt về các sự kiện tin tức. Câu trả lời được tổng hợp <strong>chỉ từ các bài báo trong kho</strong>, kèm trích dẫn nguyên văn và liên kết tới bài gốc.
      </p>
      <ul className="chat-facts">
        {s && s.articles > 0 && (
          <li>Nguồn dữ liệu: <strong className="tnum">{s.articles.toLocaleString("vi-VN")}</strong> bài từ {s.sources.length} báo;
            cập nhật đến ngày <strong>{fmtDate(s.to_date)}</strong>.</li>
        )}
        {status?.single_turn === false ? (
          <li>Trợ lý <strong>nhớ ngữ cảnh các câu gần nhất</strong> trong cùng cuộc trò chuyện để bạn hỏi tiếp dễ dàng.</li>
        ) : (
          <li>Mỗi câu được trả lời độc lập — hãy nêu rõ tên sự kiện, nhân vật hoặc khoảng thời gian.</li>
        )}
        {isAdmin && (
          <li><span className="admin-chip">Quản trị</span> Lần hỏi đầu sau thời gian rảnh cần khởi động GPU Modal nên có thể mất vài phút.</li>
        )}
      </ul>
      {children}
    </div>
  );
}
