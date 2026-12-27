import { useEffect, useState, type KeyboardEvent } from "react";
import type { LiveFlow } from "../../api/client";
import { useLiveFlow } from "../../api/queries";
import { IconAlert, IconCheck } from "../../components/Icons";
import { ErrorBox, Loading } from "../../components/Status";
import { fmtDec, fmtInt, fmtPct, timeAgo, vnClock } from "../../lib/format";
import { sourceMeta } from "../../lib/sources";
import { useTitle } from "../../lib/useTitle";

type FlowStatus = LiveFlow["overall"];
type StepKey = "crawler" | "postgres" | "worker" | "rag_sync" | "qdrant" | "api" | "web" | "chat";

const INTERVALS: readonly { label: string; ms: number | false }[] = [
  { label: "2s", ms: 2_000 },
  { label: "5s", ms: 5_000 },
  { label: "10s", ms: 10_000 },
  { label: "Tạm dừng", ms: false },
];

const STEP_CHIPS: readonly { id: StepKey; label: string }[] = [
  { id: "crawler", label: "Crawler" },
  { id: "postgres", label: "Postgres" },
  { id: "worker", label: "Worker (4 bước)" },
  { id: "rag_sync", label: "Đồng bộ RAG" },
  { id: "qdrant", label: "Qdrant / BM25" },
  { id: "api", label: "API" },
  { id: "web", label: "Web" },
  { id: "chat", label: "Hỏi đáp" },
];

const STATUS_LABEL: Record<FlowStatus, string> = {
  ok: "Hoạt động tốt",
  warn: "Cảnh báo",
  bad: "Có lỗi",
  off: "Đang tắt",
};

const STEP_VI: Record<string, string> = {
  embed: "Embedding",
  recluster: "Gom cụm",
  name: "Đặt tên",
  trend: "Xu hướng",
};

const STEP_TITLE: Record<string, string> = {
  embed: "1 · Embedding",
  recluster: "2 · Gom cụm",
  name: "3 · Đặt tên (ViT5)",
  trend: "4 · Xu hướng",
};

const SRC_STATUS_VI: Record<string, string> = {
  ok: "Xong",
  completed: "Xong",
  running: "Đang chạy",
  queued: "Chờ",
  partial: "Một phần",
  failed: "Lỗi",
  blocked: "Bị chặn",
  interrupted: "Bị ngắt",
};

const PHASE_VI: Record<string, string> = {
  discover: "Tìm URL",
  discovering: "Tìm URL",
  discovery: "Đang quét",
  fetch: "Tải bài",
  fetching: "Tải bài",
  parse: "Tách nội dung",
  processing: "Đang xử lý",
  persist: "Ghi Postgres",
  done: "Hoàn tất",
  finished: "Xong",
  completed: "Hoàn tất",
};

const fmtSec = (s: number | null | undefined) =>
  s == null ? "—" : s < 1 ? `${fmtDec(s, 2)}s` : `${fmtDec(s, 1)}s`;

function StatusTag({ status, text }: { status: FlowStatus; text?: string }) {
  const cls = status === "ok" ? "ok" : status === "warn" ? "warn" : status === "bad" ? "bad" : "grey";
  return (
    <span className={`tag ${cls}`}>
      {status === "ok" ? <IconCheck size={14} /> : <IconAlert size={14} />}
      {text ?? STATUS_LABEL[status]}
    </span>
  );
}

function srcBadgeCls(status: string | null | undefined, nErrors: number): string {
  if (status === "failed" || status === "blocked") return "bad";
  if (status === "running") return "ok";
  if (status === "partial" || status === "interrupted" || nErrors > 0) return "warn";
  if (status === "completed" || status === "ok") return "ok";
  return "neutral";
}

function stepStatuses(d: LiveFlow): Record<StepKey, FlowStatus> {
  const r = d.rag;
  const ragStoreStatus: FlowStatus = r.qdrant_ok && r.bm25_ok ? "ok" : r.qdrant_ok || r.bm25_ok ? "warn" : "bad";
  const ragSyncStatus: FlowStatus = r.last_sync_status === "failed"
    ? "bad"
    : r.sync_running
      ? "ok"
      : r.pending_articles > 0
        ? "warn"
        : r.auto_sync_enabled
          ? "ok"
          : "off";
  const chatStatus: FlowStatus = d.api.status === "ok" && (r.qdrant_ok || r.bm25_ok)
    ? (r.qdrant_ok && r.bm25_ok ? "ok" : "warn")
    : "bad";
  return {
    crawler: d.crawler.status,
    postgres: d.postgres.status,
    worker: d.worker.status,
    rag_sync: ragSyncStatus,
    qdrant: ragStoreStatus,
    api: d.api.status,
    web: d.api.status,
    chat: chatStatus,
  };
}

/** Trang theo dõi luồng dữ liệu trực tiếp (/admin/he-thong) — bố cục Master-Detail + tài nguyên máy chủ + biểu đồ trực tiếp. */
export function LiveFlowPage() {
  useTitle("Luồng hệ thống");
  const [intervalMs, setIntervalMs] = useState<number | false>(2_000);
  const [selected, setSelected] = useState<StepKey>("crawler");
  const [nowMs, setNowMs] = useState(() => Date.now());
  const q = useLiveFlow(intervalMs);

  useEffect(() => {
    const id = window.setInterval(() => setNowMs(Date.now()), 1_000);
    return () => window.clearInterval(id);
  }, []);

  const ageSec = q.dataUpdatedAt ? Math.max(0, Math.floor((nowMs - q.dataUpdatedAt) / 1_000)) : null;
  const pulseCls = intervalMs === false || q.isError
    ? "live-pulse"
    : `live-pulse on flow-pulse-${q.data?.overall ?? "ok"}`;

  return (
    <div className="page">
      <div className="page-head rise live-head">
        <div>
          <h1>Luồng hệ thống trực tiếp</h1>
          <p>
            Theo dõi dòng dữ liệu trực tiếp theo thời gian thực. Bấm vào bất kỳ bước nào trên sơ đồ để xem biểu đồ và thông tin chi tiết của riêng bước đó.
          </p>
        </div>

        <div className="live-controls" role="group" aria-label="Điều khiển tự động cập nhật">
          <span className={pulseCls} aria-hidden="true" />
          <span className="hint tnum" style={{ margin: 0 }} aria-live="polite">
            {q.data
              ? <>Cập nhật {ageSec ?? 0} giây trước ({vnClock(q.data.generated_at).hhmm}){q.isFetching ? " · …" : ""}</>
              : "Đang tải…"}
          </span>
          <div className="seg" role="group" aria-label="Chu kỳ cập nhật">
            {INTERVALS.map((opt) => (
              <button
                key={opt.label}
                type="button"
                aria-pressed={intervalMs === opt.ms}
                onClick={() => setIntervalMs(opt.ms)}
              >
                {opt.label}
              </button>
            ))}
          </div>
          <button type="button" className="btn-ghost sm" onClick={() => q.refetch()} disabled={q.isFetching}>
            Tải lại
          </button>
        </div>
      </div>

      {q.isPending && <Loading lines={6} h={44} />}
      {q.error && !q.data && (
        <ErrorBox
          error={q.error}
          onRetry={() => q.refetch()}
          hint="Trang này cần API (:8000) kết nối được Postgres (DATABASE_URL)."
        />
      )}
      {q.isError && q.data && (
        <p className="flow-banner warn" role="status" style={{ margin: 0 }}>
          <IconAlert size={15} />
          <span>Không cập nhật được lượt mới nhất — đang hiển thị dữ liệu gần nhất.</span>
        </p>
      )}
      {q.data && <MasterDetail d={q.data} nowMs={nowMs} selected={selected} onSelect={setSelected} />}
    </div>
  );
}

function MasterDetail({
  d,
  nowMs,
  selected,
  onSelect,
}: {
  d: LiveFlow;
  nowMs: number;
  selected: StepKey;
  onSelect: (id: StepKey) => void;
}) {
  const statuses = stepStatuses(d);
  return (
    <>
      {/* ── Phần 1: Master — Sơ đồ luồng trực tiếp + chip chọn nhanh ── */}
      <section aria-labelledby="h-flow-map" className="card pad-sm rise">
        <div className="card-head">
          <div>
            <h2 id="h-flow-map" style={{ fontSize: 18 }}>Sơ đồ luồng trực tiếp</h2>
            <p className="hint">
              Bấm vào bất kỳ bước nào để xem biểu đồ và thông tin chi tiết ở khung bên dưới.
            </p>
          </div>
          <StatusTag status={d.overall} text={`Tổng thể: ${STATUS_LABEL[d.overall]}`} />
        </div>

        <div className="sys-diagram-wrap" tabIndex={0} aria-label="Sơ đồ luồng hệ thống trực tiếp">
          <FlowDiagram d={d} statuses={statuses} selected={selected} onSelect={onSelect} />
        </div>

        <div className="flow-step-chips" role="tablist" aria-label="Chọn bước để xem chi tiết">
          {STEP_CHIPS.map((ch) => (
            <button
              key={ch.id}
              type="button"
              role="tab"
              aria-selected={selected === ch.id}
              className={`flow-chip${selected === ch.id ? " on" : ""}`}
              onClick={() => onSelect(ch.id)}
            >
              <span className={`flow-chip-dot ${statuses[ch.id]}`} aria-hidden="true" />
              {ch.label}
            </button>
          ))}
        </div>
      </section>

      {/* ── Phần 2: Tài nguyên máy chủ (hiển thị ngay cho quản trị viên) ── */}
      {d.host && <HostResourcesCard host={d.host} />}

      {/* ── Phần 3: Detail — Chỉ hiển thị biểu đồ & chi tiết của bước đang chọn ── */}
      <StepDetailPanel d={d} statuses={statuses} nowMs={nowMs} selected={selected} />
    </>
  );
}

function HostResourcesCard({ host: h }: { host: NonNullable<LiveFlow["host"]> }) {
  const ramUsedMb = Math.max(0, h.ram_total_mb - h.ram_free_mb);
  const ramPct = h.ram_total_mb > 0 ? Math.min(100, Math.round((ramUsedMb / h.ram_total_mb) * 100)) : 0;
  const swapPct = Math.min(100, Math.round((h.swap_used_mb / Math.max(1024, h.ram_total_mb)) * 100));
  const loadPct = Math.min(100, Math.round((h.load_1m / 8) * 100));
  const health: FlowStatus = ramPct > 88 || h.load_1m > 6 ? "bad" : ramPct > 72 || h.swap_used_mb > 1024 || h.load_1m > 3 ? "warn" : "ok";

  return (
    <section aria-labelledby="h-host-res" className="card pad-sm rise">
      <div className="card-head">
        <div>
          <h2 id="h-host-res" style={{ fontSize: 17 }}>Tài nguyên máy chủ</h2>
          <p className="hint tnum">
            RAM trống <b>{fmtInt(h.ram_free_mb)} MB</b> / {fmtInt(h.ram_total_mb)} MB · Swap đang dùng{" "}
            <b>{fmtInt(h.swap_used_mb)} MB</b> · Load trung bình 1 phút <b>{fmtDec(h.load_1m, 2)}</b>.
          </p>
        </div>
        <StatusTag status={health} />
      </div>

      <dl className="flow-kpis" style={{ marginTop: 0, marginBottom: 12 }}>
        <div>
          <dt>RAM trống / tổng</dt>
          <dd className="tnum">{fmtInt(h.ram_free_mb)} / {fmtInt(h.ram_total_mb)} MB</dd>
        </div>
        <div>
          <dt>RAM đang dùng</dt>
          <dd className="tnum">{fmtInt(ramUsedMb)} MB ({ramPct}%)</dd>
        </div>
        <div>
          <dt>Swap đang dùng</dt>
          <dd className="tnum">{fmtInt(h.swap_used_mb)} MB</dd>
        </div>
        <div>
          <dt>Load CPU (1 phút)</dt>
          <dd className="tnum">{fmtDec(h.load_1m, 2)}</dd>
        </div>
      </dl>

      <div className="flow-chart-box">
        <ul className="flow-bar-chart" aria-label="Biểu đồ tài nguyên máy chủ">
          <li>
            <span className="flow-chart-lbl">RAM đang dùng</span>
            <span className="flow-bar">
              <span className={`flow-fill ${ramPct > 88 ? "bad" : ramPct > 72 ? "warn" : "ok"}`} style={{ width: `${ramPct}%` }} />
            </span>
            <span className="flow-chart-val tnum">
              {fmtInt(ramUsedMb)} / {fmtInt(h.ram_total_mb)} MB ({ramPct}% · trống {fmtInt(h.ram_free_mb)} MB)
            </span>
          </li>
          <li>
            <span className="flow-chart-lbl">Swap đang dùng</span>
            <span className="flow-bar">
              <span className={`flow-fill ${h.swap_used_mb > 1024 ? "warn" : "running"}`} style={{ width: `${h.swap_used_mb > 0 ? Math.max(2, swapPct) : 0}%` }} />
            </span>
            <span className="flow-chart-val tnum">{fmtInt(h.swap_used_mb)} MB</span>
          </li>
          <li>
            <span className="flow-chart-lbl">Tải CPU (1 phút)</span>
            <span className="flow-bar">
              <span className={`flow-fill ${h.load_1m > 6 ? "bad" : h.load_1m > 3 ? "warn" : "ok"}`} style={{ width: `${Math.max(2, loadPct)}%` }} />
            </span>
            <span className="flow-chart-val tnum">{fmtDec(h.load_1m, 2)}</span>
          </li>
        </ul>
      </div>
    </section>
  );
}

// ------------------------------------------------------------------ Sơ đồ SVG trực tiếp
interface FlowNodeDef {
  id: string;
  target: StepKey;
  x: number;
  y: number;
  w: number;
  h: number;
  title: string;
  sub: string;
  status: FlowStatus;
}

interface FlowEdgeDef {
  d: string;
  flowing: boolean;
  tone: FlowStatus;
}

function FlowDiagram({
  d,
  statuses,
  selected,
  onSelect,
}: {
  d: LiveFlow;
  statuses: Record<StepKey, FlowStatus>;
  selected: StepKey;
  onSelect: (id: StepKey) => void;
}) {
  const c = d.crawler, p = d.postgres, w = d.worker, r = d.rag, a = d.api;
  const crawling = c.reachable && (Boolean(c.active_job_id) || c.sources.some((s) => s.status === "running"));

  const crawlerSub = !c.reachable && !c.stale
    ? "Không phản hồi"
    : c.stale
      ? "Dữ liệu cũ (60s)"
      : crawling
        ? "Đang cào…"
        : c.enabled
          ? `Chờ (${c.interval_minutes ?? "?"}p)`
          : "Lịch đang tắt";

  const workerSub = w.active_step
    ? `Đang: ${STEP_VI[w.active_step] ?? w.active_step}`
    : w.status === "bad"
      ? "Bước cuối lỗi"
      : w.alive
        ? "Đang trực"
        : "Tắt";

  const ragSyncSub = r.sync_running
    ? "Đang đồng bộ…"
    : r.pending_articles > 0
      ? `${fmtInt(r.pending_articles)} bài chờ`
      : r.auto_sync_enabled
        ? "Tự động bật"
        : "Tự động tắt";

  const ragStoreSub = `${r.qdrant_ok ? "Qdrant bật" : "Qdrant tắt"} · ${r.bm25_ok ? "BM25 bật" : "BM25 tắt"}`;
  const apiSub = a.data_version != null ? `${a.backend} · v${a.data_version}` : a.backend;
  const chatSub = r.qdrant_ok && r.bm25_ok
    ? "Hybrid"
    : r.bm25_ok
      ? "Chỉ BM25"
      : r.qdrant_ok
        ? "Chỉ Qdrant"
        : "Tạm ngưng";

  const nodes: FlowNodeDef[] = [
    { id: "news", target: "crawler", x: 16, y: 42, w: 120, h: 74, title: "8 Báo", sub: "RSS · sitemap", status: c.reachable ? "ok" : c.stale ? "warn" : "off" },
    { id: "crawler", target: "crawler", x: 168, y: 42, w: 136, h: 74, title: "Crawler", sub: crawlerSub, status: statuses.crawler },
    { id: "postgres", target: "postgres", x: 336, y: 42, w: 140, h: 74, title: "Postgres", sub: `${fmtInt(p.articles)} bài`, status: statuses.postgres },
    { id: "worker", target: "worker", x: 508, y: 42, w: 136, h: 74, title: "Worker", sub: workerSub, status: statuses.worker },
    { id: "api", target: "api", x: 676, y: 42, w: 124, h: 74, title: "API", sub: apiSub, status: statuses.api },
    { id: "web", target: "web", x: 832, y: 42, w: 112, h: 74, title: "Web", sub: `${fmtInt(p.events_open)} sự kiện`, status: statuses.web },
    { id: "rag_sync", target: "rag_sync", x: 336, y: 208, w: 140, h: 74, title: "RAG Sync", sub: ragSyncSub, status: statuses.rag_sync },
    { id: "qdrant", target: "qdrant", x: 508, y: 208, w: 150, h: 74, title: "Qdrant / BM25", sub: ragStoreSub, status: statuses.qdrant },
    { id: "chat", target: "chat", x: 832, y: 208, w: 112, h: 74, title: "Hỏi đáp", sub: chatSub, status: statuses.chat },
  ];

  const edges: FlowEdgeDef[] = [
    { d: "M136 79 L166 79", flowing: crawling, tone: statuses.crawler },
    { d: "M304 79 L334 79", flowing: crawling || (p.new_1h > 0 && c.reachable), tone: statuses.crawler },
    { d: "M476 79 L506 79", flowing: w.alive, tone: statuses.worker },
    { d: "M644 79 L674 79", flowing: w.alive, tone: statuses.worker === "ok" ? statuses.api : statuses.worker },
    { d: "M800 79 L830 79", flowing: a.status === "ok", tone: statuses.api },
    { d: "M406 116 L406 206", flowing: r.sync_running, tone: statuses.rag_sync },
    { d: "M476 245 L506 245", flowing: r.sync_running, tone: statuses.qdrant },
    { d: "M658 245 L720 245 L720 118", flowing: r.qdrant_ok || r.bm25_ok, tone: statuses.qdrant },
    { d: "M756 116 L756 245 L830 245", flowing: a.status === "ok" && (r.qdrant_ok || r.bm25_ok), tone: statuses.chat },
  ];

  const act = (target: StepKey, title: string, isOn: boolean) => ({
    role: "button" as const,
    tabIndex: 0,
    "aria-pressed": isOn,
    "aria-label": `${title} — bấm để xem chi tiết`,
    onClick: () => onSelect(target),
    onKeyDown: (e: KeyboardEvent) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        onSelect(target);
      }
    },
  });

  return (
    <svg className="flow-svg" viewBox="0 0 960 330" role="group" aria-label="Sơ đồ luồng dữ liệu trực tiếp">
      <defs>
        {(["ok", "warn", "bad", "off"] as const).map((t) => (
          <marker
            key={t}
            id={`flow-arr-${t}`}
            viewBox="0 0 10 10"
            refX="8.5"
            refY="5"
            markerWidth="6.5"
            markerHeight="6.5"
            orient="auto-start-reverse"
          >
            <path d="M0 0 L10 5 L0 10 z" className={`flow-arrow ${t}`} />
          </marker>
        ))}
      </defs>

      <text className="flow-branch-lbl" x="18" y="24">LUỒNG SỰ KIỆN · CÀO → GOM CỤM → HIỂN THỊ</text>
      <text className="flow-branch-lbl" x="336" y="192">LUỒNG HỎI ĐÁP (RAG)</text>

      {edges.map((e, i) => (
        <path
          key={i}
          d={e.d}
          className={`flow-edge ${e.tone}${e.flowing ? " flowing" : ""}`}
          markerEnd={`url(#flow-arr-${e.tone})`}
        />
      ))}

      {nodes.map((n) => {
        const isOn = n.id === selected;
        return (
          <g
            key={n.id}
            className={`flow-node ${n.status}${isOn ? " on" : ""}`}
            {...act(n.target, `${n.title}: ${n.sub}`, isOn)}
          >
            <title>Bấm để xem biểu đồ và chi tiết: {n.title}</title>
            <rect x={n.x} y={n.y} width={n.w} height={n.h} rx="14" />
            <circle className={`flow-dot ${n.status}`} cx={n.x + n.w - 14} cy={n.y + 14} r="4.5" />
            <text className="flow-node-title" x={n.x + n.w / 2} y={n.y + 34} textAnchor="middle">{n.title}</text>
            <text className="flow-node-sub" x={n.x + n.w / 2} y={n.y + 55} textAnchor="middle">{n.sub}</text>
          </g>
        );
      })}

      <g className="flow-legend-svg" aria-hidden="true" transform="translate(18, 224)">
        <circle className="flow-dot ok" cx="6" cy="6" r="4.5" />
        <text x="18" y="10">Ổn</text>
        <circle className="flow-dot warn" cx="68" cy="6" r="4.5" />
        <text x="80" y="10">Cảnh báo</text>
        <circle className="flow-dot bad" cx="164" cy="6" r="4.5" />
        <text x="176" y="10">Lỗi</text>
        <circle className="flow-dot off" cx="222" cy="6" r="4.5" />
        <text x="234" y="10">Tắt</text>
        <line x1="0" y1="30" x2="36" y2="30" className="flow-edge ok flowing" />
        <text x="44" y="34">Đang chảy dữ liệu</text>
        <line x1="0" y1="52" x2="36" y2="52" className="flow-edge off" />
        <text x="44" y="56">Đang nghỉ / tắt</text>
      </g>
    </svg>
  );
}

// ------------------------------------------------------------------ Phần 2: Khung Chi tiết & Biểu đồ theo bước đang chọn
function StepDetailPanel({
  d,
  statuses,
  nowMs,
  selected,
}: {
  d: LiveFlow;
  statuses: Record<StepKey, FlowStatus>;
  nowMs: number;
  selected: StepKey;
}) {
  return (
    <section aria-labelledby="h-step-detail" className="card pad-sm rise flow-detail" key={selected}>
      {selected === "crawler" && <CrawlerDetail d={d} />}
      {selected === "worker" && <WorkerDetail d={d} nowMs={nowMs} />}
      {selected === "postgres" && <PostgresDetail d={d} nowMs={nowMs} />}
      {(selected === "rag_sync" || selected === "qdrant" || selected === "chat") && (
        <RagDetail d={d} mode={selected} status={statuses[selected]} nowMs={nowMs} />
      )}
      {(selected === "api" || selected === "web") && <ApiWebDetail d={d} mode={selected} />}
    </section>
  );
}

// ------------------------------------------------------------------ 2a. Crawler 8 báo
function CrawlerDetail({ d }: { d: LiveFlow }) {
  const c = d.crawler;
  const sumClean = c.sources.reduce((a, s) => a + s.clean, 0);
  const sumInserted = c.sources.reduce((a, s) => a + s.inserted, 0);
  const sumRejected = c.sources.reduce((a, s) => a + s.rejected, 0);
  const sumFailed = c.sources.reduce((a, s) => a + s.failed, 0);

  return (
    <>
      <div className="card-head">
        <div>
          <h2 id="h-step-detail" style={{ fontSize: 18 }}>Crawler 8 báo (:8002)</h2>
          <p className="hint tnum">
            {c.active_job_id
              ? <>Đang chạy job <code>{c.active_job_id.slice(0, 8)}</code> · sạch {fmtInt(sumClean)} · nạp mới {fmtInt(sumInserted)} · loại {fmtInt(sumRejected)} · lỗi {fmtInt(sumFailed)}.</>
              : c.reachable || c.stale
                ? <>Lịch {c.enabled ? `${c.interval_minutes ?? "?"} phút/lần` : "đang tắt"}
                    {c.next_run_at ? ` · lượt kế ${vnClock(c.next_run_at).hhmm}` : ""} · lượt cuối: sạch {fmtInt(sumClean)}, nạp {fmtInt(sumInserted)}.</>
                : "Không kết nối được dịch vụ crawler (:8002). Kiểm tra `make crawler`."}
          </p>
        </div>
        <StatusTag
          status={c.status}
          text={c.stale ? "Dữ liệu cũ (60s)" : c.active_job_id ? "Đang cào" : STATUS_LABEL[c.status]}
        />
      </div>

      {c.stale && (
        <p className="flow-banner warn" role="status">
          <IconAlert size={15} />
          <span>Crawler đang bận hoặc tạm không phản hồi; hiển thị ảnh chụp trong 60 giây gần nhất.</span>
        </p>
      )}

      {c.sources.length === 0 ? (
        <p className="hint">Chưa có dữ liệu từng báo từ lượt cào gần nhất.</p>
      ) : (
        <>
          <div className="flow-chart-box">
            <div className="row-between" style={{ marginBottom: 10 }}>
              <h3 className="flow-subhead">Phân bổ kết quả theo từng báo (trực tiếp)</h3>
              <div className="flow-chart-legend" aria-hidden="true">
                <span><i className="ok" />Sạch ({fmtInt(sumClean)})</span>
                <span><i className="warn" />Loại ({fmtInt(sumRejected)})</span>
                <span><i className="bad" />Lỗi ({fmtInt(sumFailed)})</span>
                <span><i className="wait" />Chờ</span>
              </div>
            </div>
            <ul className="flow-stack-chart" aria-label="Biểu đồ kết quả cào theo báo">
              {c.sources.map((s) => {
                const m = sourceMeta(s.source);
                const total = Math.max(s.discovered, s.processed, s.clean + s.rejected + s.failed, 1);
                const wClean = (s.clean / total) * 100;
                const wRej = (s.rejected / total) * 100;
                const wFail = (s.failed / total) * 100;
                const shownTotal = Math.max(s.discovered, s.processed);
                return (
                  <li key={s.source}>
                    <span className="flow-chart-lbl" title={m.name}>{m.name}</span>
                    <span className="flow-stack-track" title={`Sạch ${s.clean} · Loại ${s.rejected} · Lỗi ${s.failed} / ${shownTotal}`}>
                      {wClean > 0 && <span className="seg-ok" style={{ width: `${wClean}%` }} />}
                      {wRej > 0 && <span className="seg-warn" style={{ width: `${wRej}%` }} />}
                      {wFail > 0 && <span className="seg-bad" style={{ width: `${wFail}%` }} />}
                    </span>
                    <span className="flow-chart-val tnum">
                      <b>{fmtInt(s.clean)}</b> / {fmtInt(shownTotal)}
                    </span>
                  </li>
                );
              })}
            </ul>
          </div>

          <ul className="flow-src-grid" aria-label="Chi tiết từng báo">
            {c.sources.map((s) => {
              const m = sourceMeta(s.source);
              const total = Math.max(s.discovered, s.processed);
              const pct = total > 0 ? Math.min(100, Math.round((s.processed / total) * 100)) : (s.status === "completed" ? 100 : 0);
              const countText = s.processed > s.discovered && s.discovered > 0
                ? `${fmtInt(s.processed)} bài`
                : total > 0
                  ? `${fmtInt(s.processed)}/${fmtInt(total)} (${pct}%)`
                  : "";
              const badge = srcBadgeCls(s.status, s.n_errors);
              return (
                <li key={s.source} className="flow-src-card">
                  <div className="flow-src-head">
                    <span className="flow-src-name" title={m.name}>
                      <span className="src-ini" style={{ background: m.bg, color: m.fg }} aria-hidden="true">{m.ini}</span>
                      <span>{m.name}</span>
                    </span>
                    <span className={`badge ${badge} flow-src-badge`}>
                      {s.status ? (SRC_STATUS_VI[s.status] ?? s.status) : "—"}
                    </span>
                  </div>
                  <div className="small muted tnum">
                    {s.phase ? (PHASE_VI[s.phase] ?? s.phase) : "Chờ"}
                    {countText ? ` · ${countText}` : ""}
                  </div>
                  <span className="flow-bar" aria-hidden="true">
                    <span className={`flow-fill ${badge === "bad" ? "bad" : badge === "ok" ? "ok" : ""}`} style={{ width: `${pct}%` }} />
                  </span>
                  <div className="flow-src-nums tnum">
                    <span>Sạch <b>{fmtInt(s.clean)}</b></span>
                    <span>Nạp <b>{fmtInt(s.inserted)}</b></span>
                    <span>Loại <b>{fmtInt(s.rejected)}</b></span>
                    {s.failed > 0 && <span className="live-bad-text">Lỗi {fmtInt(s.failed)}</span>}
                  </div>
                  {s.n_errors > 0 && (
                    <div className="flow-src-err" title={s.errors[0] ?? ""}>
                      <IconAlert size={13} />
                      <span>{s.errors[0] ?? `${s.n_errors} lỗi`}</span>
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        </>
      )}
    </>
  );
}

// ------------------------------------------------------------------ 2b. Worker sự kiện (4 bước ML + biểu đồ thời gian)
function WorkerDetail({ d, nowMs }: { d: LiveFlow; nowMs: number }) {
  const w = d.worker;
  const steps = w.steps ?? [];
  const maxSec = Math.max(0.01, ...steps.map((s) => s.seconds ?? 0));

  return (
    <>
      <div className="card-head">
        <div>
          <h2 id="h-step-detail" style={{ fontSize: 18 }}>Worker sự kiện (4 bước ML)</h2>
          <p className="hint tnum">
            {w.alive ? "Tiến trình đang giữ khoá chạy trên DB" : "Tiến trình hiện không chạy"} · Chờ embed (7 ngày):{" "}
            <b style={w.pending_embed > 0 ? { color: "var(--warn)" } : undefined}>{fmtInt(w.pending_embed)} bài</b>
            {w.last_step ? ` · gần nhất: ${STEP_VI[w.last_step] ?? w.last_step} (${timeAgo(w.last_at, nowMs)})` : ""}.
          </p>
        </div>
        <StatusTag
          status={w.status}
          text={w.alive ? (w.active_step ? `Đang: ${STEP_VI[w.active_step] ?? w.active_step}` : "Đang chạy") : STATUS_LABEL[w.status]}
        />
      </div>

      {w.last_error && (
        <p className="flow-banner bad" role="status">
          <IconAlert size={15} />
          <span>Lỗi bước gần nhất: {w.last_error}</span>
        </p>
      )}

      <ol className="flow-steps" aria-label="4 bước của Worker sự kiện">
        {steps.map((s) => {
          const badge = s.running
            ? { cls: "ok flow-step-run", label: "Đang chạy" }
            : s.status === "ok"
              ? { cls: "ok", label: "Ổn" }
              : s.status === "bad"
                ? { cls: "bad", label: "Lỗi" }
                : s.status === "warn"
                  ? { cls: "warn", label: "Tạm dừng" }
                  : { cls: "neutral", label: "Chưa chạy" };
          const barCls = s.running
            ? (s.pct != null ? "running" : "indeterminate")
            : s.status === "ok"
              ? "ok"
              : s.status === "bad"
                ? "bad"
                : "";
          const barW = s.running
            ? (s.pct != null ? `${s.pct}%` : undefined)
            : s.status === "ok" || s.status === "bad"
              ? "100%"
              : "0%";
          const at = s.finished_at ?? s.started_at;
          return (
            <li key={s.step} className={`flow-step-card${s.running ? " running" : ""}${s.status === "bad" ? " bad" : ""}`}>
              <div className="flow-src-head">
                <strong style={{ fontSize: 14.5 }}>{STEP_TITLE[s.step] ?? s.step}</strong>
                <span className={`badge ${badge.cls} flow-src-badge`}>{badge.label}</span>
              </div>
              {s.version && <div className="small muted"><code>{s.version}</code></div>}
              <span className="flow-bar" aria-hidden="true">
                <span className={`flow-fill ${barCls}`} style={barW != null ? { width: barW } : undefined} />
              </span>
              <div className="small tnum flow-step-meta">
                {s.running ? (
                  s.pct != null && s.done != null && s.total != null ? (
                    <><b>{fmtInt(s.done)}/{fmtInt(s.total)}</b> ({fmtDec(s.pct, 1)}%){s.seconds != null ? ` · ${fmtSec(s.seconds)}` : ""}</>
                  ) : (
                    <>Đang xử lý…{s.seconds != null ? ` · ${fmtSec(s.seconds)}` : ""}</>
                  )
                ) : s.status === "ok" ? (
                  <>
                    <span>{s.summary ?? "Hoàn tất"}</span>
                    <span className="muted">
                      {[fmtSec(s.seconds), at ? timeAgo(at, nowMs) : ""].filter(Boolean).join(" · ")}
                    </span>
                  </>
                ) : s.status === "off" ? (
                  <span className="muted">Chưa có lượt chạy</span>
                ) : (
                  <span className="muted">{at ? timeAgo(at, nowMs) : "—"}</span>
                )}
              </div>
              {s.step === "embed" && w.pending_embed > 0 && (
                <div className="small tnum" style={{ color: "var(--warn)", fontWeight: 700 }}>
                  Chờ xử lý: {fmtInt(w.pending_embed)} bài
                </div>
              )}
              {s.error && (
                <div className="flow-src-err" title={s.error}>
                  <IconAlert size={13} />
                  <span>{s.error}</span>
                </div>
              )}
            </li>
          );
        })}
      </ol>

      <div className="flow-chart-box" style={{ marginTop: 14 }}>
        <h3 className="flow-subhead" style={{ marginBottom: 10 }}>Thời gian xử lý từng bước (lượt gần nhất)</h3>
        <ul className="flow-bar-chart" aria-label="Biểu đồ thời gian xử lý 4 bước Worker">
          {steps.map((s) => {
            const sec = s.seconds ?? 0;
            const pct = sec > 0 ? Math.max(2, (sec / maxSec) * 100) : 0;
            return (
              <li key={s.step}>
                <span className="flow-chart-lbl">{STEP_TITLE[s.step] ?? s.step}</span>
                <span className="flow-bar">
                  <span
                    className={`flow-fill ${s.running ? "running" : s.status === "bad" ? "bad" : "ok"}`}
                    style={{ width: `${pct}%` }}
                  />
                </span>
                <span className="flow-chart-val tnum">{fmtSec(s.seconds)}</span>
              </li>
            );
          })}
        </ul>
      </div>
    </>
  );
}

// ------------------------------------------------------------------ 2c. Postgres
function PostgresDetail({ d, nowMs }: { d: LiveFlow; nowMs: number }) {
  const p = d.postgres, r = d.rag, w = d.worker;
  const total = Math.max(1, p.articles);
  const rows = [
    { label: "Đã vào chỉ mục RAG", n: r.rag_articles, pct: (r.rag_articles / total) * 100, cls: "ok" },
    { label: "Chưa vào chỉ mục RAG", n: r.pending_articles, pct: (r.pending_articles / total) * 100, cls: "warn" },
    { label: "Chờ embed (7 ngày)", n: w.pending_embed, pct: (w.pending_embed / total) * 100, cls: "running" },
    { label: "Bài mới 1 giờ qua", n: p.new_1h, pct: (p.new_1h / total) * 100, cls: "running" },
  ];

  return (
    <>
      <div className="card-head">
        <div>
          <h2 id="h-step-detail" style={{ fontSize: 18 }}>PostgreSQL (kho dữ liệu vận hành)</h2>
          <p className="hint tnum">
            Lưu toàn bộ bài báo, vector embedding, sự kiện, điểm xu hướng và trạng thái đồng bộ RAG. Lần nạp bài cuối: {timeAgo(p.last_crawled, nowMs)}.
          </p>
        </div>
        <StatusTag status={p.status} />
      </div>

      <div className="flow-chart-box">
        <h3 className="flow-subhead" style={{ marginBottom: 10 }}>Độ phủ xử lý trên tổng {fmtInt(p.articles)} bài báo</h3>
        <ul className="flow-bar-chart" aria-label="Biểu đồ độ phủ xử lý dữ liệu Postgres">
          {rows.map((x) => (
            <li key={x.label}>
              <span className="flow-chart-lbl">{x.label}</span>
              <span className="flow-bar">
                <span className={`flow-fill ${x.cls}`} style={{ width: `${x.n > 0 ? Math.max(1.5, Math.min(100, x.pct)) : 0}%` }} />
              </span>
              <span className="flow-chart-val tnum">{fmtInt(x.n)} ({fmtPct(x.n, p.articles)})</span>
            </li>
          ))}
        </ul>
      </div>

      <dl className="flow-kpis">
        <div><dt>Tổng bài báo</dt><dd className="tnum">{fmtInt(p.articles)}</dd></div>
        <div><dt>Bài mới 1 giờ qua</dt><dd className="tnum">+{fmtInt(p.new_1h)}</dd></div>
        <div><dt>Sự kiện đang mở</dt><dd className="tnum">{fmtInt(p.events_open)}</dd></div>
        <div><dt>Lần nạp gần nhất</dt><dd className="tnum">{timeAgo(p.last_crawled, nowMs)}</dd></div>
      </dl>
    </>
  );
}

// ------------------------------------------------------------------ 2d. Nhánh RAG (Đồng bộ RAG / Qdrant & BM25 / Hỏi đáp)
function RagDetail({
  d,
  mode,
  status,
  nowMs,
}: {
  d: LiveFlow;
  mode: "rag_sync" | "qdrant" | "chat";
  status: FlowStatus;
  nowMs: number;
}) {
  const r = d.rag, p = d.postgres;
  const total = Math.max(1, p.articles);
  const idxPct = Math.min(100, (r.rag_articles / total) * 100);
  const pendPct = Math.min(100 - idxPct, (r.pending_articles / total) * 100);

  const meta = {
    rag_sync: {
      title: "Đồng bộ RAG (NER → cắt đoạn → lập chỉ mục)",
      sub: `Bộ lập lịch tự động: ${r.auto_sync_enabled ? "bật" : "tắt"} · ${r.sync_running ? "đang đồng bộ…" : "đang nghỉ"} · lượt cuối: ${r.last_sync_status ?? "chưa có"} (${timeAgo(r.last_sync_at, nowMs)}).`,
    },
    qdrant: {
      title: "Chỉ mục Qdrant (:6333) & BM25",
      sub: `Qdrant: ${r.qdrant_ok ? "sẵn sàng" : "không phản hồi"} · BM25 (CURRENT.json): ${r.bm25_ok ? "sẵn sàng" : "chưa có"} · ${fmtInt(r.rag_chunks)} đoạn văn.`,
    },
    chat: {
      title: "Hỏi đáp tin tức (RAG)",
      sub: r.qdrant_ok && r.bm25_ok
        ? "Chạy đầy đủ tìm kiếm kết hợp (Hybrid: ngữ nghĩa Qdrant + từ khóa BM25)."
        : r.bm25_ok
          ? "Chế độ dự phòng: chỉ tìm bằng từ khóa BM25 do Qdrant chưa phản hồi."
          : r.qdrant_ok
            ? "Chế độ dự phòng: chỉ tìm bằng vector Qdrant do thiếu snapshot BM25."
            : "Tạm ngưng do cả Qdrant và BM25 đều chưa sẵn sàng.",
    },
  }[mode];

  return (
    <>
      <div className="card-head">
        <div>
          <h2 id="h-step-detail" style={{ fontSize: 18 }}>{meta.title}</h2>
          <p className="hint tnum">{meta.sub}</p>
        </div>
        <StatusTag status={status} />
      </div>

      {r.warning && (
        <p className={`flow-banner ${r.status === "bad" ? "bad" : "warn"}`} role="status">
          <IconAlert size={15} />
          <span>{r.warning}</span>
        </p>
      )}

      <div className="flow-chart-box">
        <div className="row-between" style={{ marginBottom: 8 }}>
          <h3 className="flow-subhead">Độ phủ chỉ mục Hỏi đáp ({fmtPct(r.rag_articles, p.articles)})</h3>
          <div className="flow-chart-legend" aria-hidden="true">
            <span><i className="ok" />Đã vào RAG ({fmtInt(r.rag_articles)})</span>
            <span><i className="warn" />Chờ đồng bộ ({fmtInt(r.pending_articles)})</span>
          </div>
        </div>
        <span className="flow-stack-track lg" aria-label={`Đã vào RAG ${fmtInt(r.rag_articles)} trên ${fmtInt(p.articles)} bài`}>
          {idxPct > 0 && <span className="seg-ok" style={{ width: `${idxPct}%` }} />}
          {pendPct > 0 && <span className="seg-warn" style={{ width: `${pendPct}%` }} />}
        </span>
      </div>

      <div className="inline" style={{ gap: 8, marginTop: 12 }}>
        <span className={`badge ${r.qdrant_ok ? "ok" : "bad"}`}>Qdrant (:6333): {r.qdrant_ok ? "Bật" : "Tắt"}</span>
        <span className={`badge ${r.bm25_ok ? "ok" : "bad"}`}>BM25 (CURRENT.json): {r.bm25_ok ? "Bật" : "Tắt"}</span>
        <span className={`badge ${r.auto_sync_enabled ? "ok" : "neutral"}`}>Tự động đồng bộ: {r.auto_sync_enabled ? "Bật" : "Tắt"}</span>
        <span className={`badge ${r.sync_running ? "ok" : "neutral"}`}>{r.sync_running ? "Đang chạy sync…" : "Đang nghỉ"}</span>
      </div>

      <dl className="flow-kpis">
        <div><dt>Bài đã lập chỉ mục</dt><dd className="tnum">{fmtInt(r.rag_articles)}</dd></div>
        <div><dt>Đoạn văn (chunks)</dt><dd className="tnum">{fmtInt(r.rag_chunks)}</dd></div>
        <div><dt>Bài chờ đồng bộ</dt><dd className="tnum">{fmtInt(r.pending_articles)}</dd></div>
        <div><dt>Lượt sync gần nhất</dt><dd className="tnum">{r.last_sync_status ?? "—"} · {timeAgo(r.last_sync_at, nowMs)}</dd></div>
      </dl>
    </>
  );
}

// ------------------------------------------------------------------ 2e. API & Web
function ApiWebDetail({ d, mode }: { d: LiveFlow; mode: "api" | "web" }) {
  const a = d.api, p = d.postgres;

  return (
    <>
      <div className="card-head">
        <div>
          <h2 id="h-step-detail" style={{ fontSize: 18 }}>
            {mode === "api" ? "API FastAPI (:8000)" : "Web giao diện công khai"}
          </h2>
          <p className="hint tnum">
            {mode === "api"
              ? `Đang phục vụ dữ liệu sự kiện từ backend "${a.backend}"${a.data_version != null ? ` (phiên bản #${a.data_version})` : ""}${a.reload_seconds != null ? `, tự nạp lại nền mỗi ${fmtDec(a.reload_seconds, 0)} giây.` : "."}`
              : `Hiển thị ${fmtInt(p.events_open)} sự kiện đang mở, bảng xu hướng và khung Hỏi đáp qua API FastAPI.`}
          </p>
        </div>
        <StatusTag status={a.status} />
      </div>

      <dl className="flow-kpis">
        <div><dt>Backend sự kiện</dt><dd><code>{a.backend}</code></dd></div>
        <div><dt>Phiên bản dữ liệu</dt><dd className="tnum">{a.data_version != null ? `#${a.data_version}` : "—"}</dd></div>
        <div><dt>Tự nạp lại nền</dt><dd className="tnum">{a.reload_seconds != null ? `${fmtDec(a.reload_seconds, 0)} giây/lần` : "Tắt"}</dd></div>
        <div><dt>Sự kiện đang mở</dt><dd className="tnum">{fmtInt(p.events_open)}</dd></div>
      </dl>
    </>
  );
}
