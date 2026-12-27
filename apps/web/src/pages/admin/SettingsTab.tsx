import { useState, type FormEvent } from "react";
import {
  usePatchCrawlerSchedule,
  useRunCrawler,
  useRunEventWorker,
  useRunRagSync,
  useSaveEventWorker,
  useSaveRagSync,
  useSystemSettings,
} from "../../api/adminQueries";
import type {
  CrawlerRunBody,
  CrawlerSettings,
  EventWorkerBlock,
  EventWorkerSettings,
  LiveFlowWorkerStep,
  PipelineChainStatus,
  RagSyncBlock,
  RagSyncSettings,
  SystemRun,
} from "../../api/system";
import { ErrorBox, Loading, errorMessage } from "../../components/Status";
import { fmtDateTime, fmtInt, timeAgo } from "../../lib/format";
import { sourceName } from "../../lib/sources";
import { useTitle } from "../../lib/useTitle";

type CrawlerSource = NonNullable<CrawlerRunBody["sources"]>[number];
type WorkerStep = LiveFlowWorkerStep["step"];

const VALID_CRAWLER_SOURCES = new Set<string>([
  "baochinhphu", "nhandan", "dantri", "qdnd", "tuoitre", "thanhnien", "vietnamnet", "vnexpress",
]);
const isCrawlerSource = (s: string): s is CrawlerSource => VALID_CRAWLER_SOURCES.has(s);

const IDLE_CHAIN: PipelineChainStatus = { active: false, stage: "idle" };

const CHAIN_STAGES: Record<Exclude<PipelineChainStatus["stage"], "idle">, string> = {
  crawling: "1/4 · Đang cào bài báo mới…",
  refreshing: "2/4 · Đang làm mới dữ liệu Postgres…",
  worker: "3/4 · Đang chạy Worker (Embedding → Gom cụm → Đặt tên → Tính điểm)…",
  reloading: "4/4 · Đang tải lại bảng sự kiện & xu hướng…",
  done: "Hoàn tất chuỗi Cào báo → Cập nhật dữ liệu → Worker!",
  failed: "Chuỗi tự động gặp lỗi",
};

const WORKER_STEP_ORDER: WorkerStep[] = ["embed", "recluster", "name", "trend"];
const WORKER_STEP_LABELS: Record<WorkerStep, string> = {
  embed: "Embedding",
  recluster: "Gom cụm",
  name: "Đặt tên",
  trend: "Xu hướng",
};
const WORKER_STEP_BUTTONS: { step: WorkerStep; label: string }[] = [
  { step: "embed", label: "Chạy Embedding" },
  { step: "recluster", label: "Chạy Gom cụm" },
  { step: "name", label: "Chạy Đặt tên" },
  { step: "trend", label: "Chạy Tính điểm" },
];
const STEP_DISPLAY: Record<string, string> = {
  ...WORKER_STEP_LABELS,
  close_old: "Đóng sự kiện cũ",
};

/** Mã lý do của bộ lập lịch RAG (eventrank/rag/auto_sync.py::Decision) → câu cho người đọc. */
const REASONS: Record<string, string> = {
  off: "chế độ đang Tắt",
  no_pending: "không có bài chờ",
  crawl_running: "đang có lượt cào, đợi xong mới đồng bộ",
  waiting_crawl: "chờ lượt cào báo kế tiếp",
  waiting_interval: "chưa tới chu kỳ",
  low_memory: "RAM trống dưới ngưỡng nên bỏ qua",
  already_running: "đang có một lượt đồng bộ khác",
  other_scheduler: "một tiến trình API khác đang giữ bộ lập lịch",
  missing_migration: "chưa áp migration 011",
  ok: "vừa đồng bộ xong",
  failed: "lần chạy gần nhất bị lỗi",
  retry_wait: "lần trước lỗi, chờ giãn cách rồi thử lại (5 → 15 → 45 phút)",
  retries_exhausted: "đã thử lại 3 lần vẫn lỗi; đợi lượt cào/chu kỳ kế tiếp",
};
const RUN_REASONS: Record<string, string> = {
  after_crawl: "sau lượt cào",
  interval_due: "theo chu kỳ",
  continue_batch: "lô tiếp theo",
  retry_failed: "thử lại",
  forced: "bấm tay",
};
const TRIGGERS: Record<string, string> = {
  auto: "Tự động",
  forced: "Đồng bộ ngay",
  manual: "Gọi API /api/rag/sync",
};
const MODES: { value: RagSyncSettings["mode"]; label: string }[] = [
  { value: "after_crawl", label: "Sau lượt cào (mặc định)" },
  { value: "interval", label: "Theo chu kỳ" },
  { value: "off", label: "Tắt" },
];
const SYNC_SCOPES: { value: RagSyncSettings["sync_scope"]; label: string }[] = [
  { value: "batch", label: "Theo số bài tối đa mỗi lượt" },
  { value: "all_new", label: "Toàn bộ bài mới (không giới hạn lô)" },
];

const minutesLabel = (m: number) => (m % 60 === 0 ? `${m / 60} giờ` : `${m} phút`);
const secondsLabel = (s: number) => (s % 60 === 0 ? minutesLabel(s / 60) : `${s} giây`);
const seconds = (s: number | null | undefined) => (s == null ? "—" : s < 90 ? `${s.toFixed(0)} giây` : `${(s / 60).toFixed(1)} phút`);

function StatusLine({ error, ok }: { error: unknown; ok?: string | null }) {
  if (error) return <p className="form-error" role="alert">{errorMessage(error)}</p>;
  if (ok) return <p className="form-ok" role="status">{ok}</p>;
  return null;
}

function RunStatus({ status }: { status: string }) {
  const cls = ["ok", "completed", "running"].includes(status)
    ? "ok"
    : status === "failed"
      ? "bad"
      : ["partial", "interrupted"].includes(status)
        ? "warn"
        : "grey";
  const text: Record<string, string> = {
    ok: "xong",
    completed: "xong",
    failed: "lỗi",
    partial: "xong một phần",
    interrupted: "bị ngắt",
    running: "đang chạy",
    queued: "chờ",
  };
  return <span className={`tag ${cls}`}>{text[status] ?? status}</span>;
}

function StepBadge({ step }: { step?: LiveFlowWorkerStep }) {
  if (!step) return <span className="tag grey">Chưa chạy</span>;
  if (step.running) return <span className="tag ok">Đang chạy</span>;
  if (step.status === "ok") return <span className="tag ok">Ổn</span>;
  if (step.status === "warn") return <span className="tag warn">Cảnh báo</span>;
  if (step.status === "bad") return <span className="tag bad">Lỗi</span>;
  return <span className="tag grey">Chưa chạy</span>;
}

/** Trang Cài đặt hệ thống: chỉnh lịch cào báo, worker sự kiện, đồng bộ RAG ngay khi đang chạy. */
type Notices = { crawler?: string | null; worker?: string | null; rag?: string | null };
type NoticeProps = { notice?: string | null; setNotice: (msg: string | null) => void };

export function SettingsTab() {
  useTitle("Cài đặt hệ thống · Quản trị");
  const q = useSystemSettings();
  // Thông báo "Đã lưu" giữ ở đây: thẻ con dựng lại (key theo cài đặt máy chủ) sau khi tải lại không làm mất nó.
  const [notices, setNotices] = useState<Notices>({});
  const notice = (k: keyof Notices) => ({
    notice: notices[k],
    setNotice: (m: string | null) => setNotices((n) => ({ ...n, [k]: m })),
  });
  return (
    <div className="stack fade" style={{ gap: 16 }}>
      <h1 className="sr-only">Quản trị — Cài đặt hệ thống</h1>
      <p className="info-box">
        Thay đổi ở đây có hiệu lực ngay khi các dịch vụ đang chạy, không phải sửa file cấu hình hay khởi động lại.
      </p>
      {q.isPending && <Loading lines={6} />}
      {q.error && <ErrorBox error={q.error} onRetry={() => q.refetch()} />}
      {q.data && !q.data.settings_available && (
        <p className="form-error" role="alert">
          Postgres chưa áp migration 011 (bảng <code>system_settings</code>): đồng bộ RAG và worker đang dùng mặc định, chưa lưu được
          cài đặt. Chạy <code>make db-migrate</code>.
        </p>
      )}
      {q.data && (
        <>
          <CrawlerCard
            key={JSON.stringify([q.data.crawler.enabled, q.data.crawler.interval_minutes, q.data.crawler.sources])}
            crawler={q.data.crawler}
            chain={q.data.pipeline_chain ?? IDLE_CHAIN}
            {...notice("crawler")}
          />
          <WorkerCard
            key={`${q.data.event_worker.updated_at ?? "mac-dinh"}`}
            block={q.data.event_worker}
            {...notice("worker")}
          />
          <RagCard
            key={`${q.data.rag_sync.updated_at ?? "mac-dinh"}`}
            block={q.data.rag_sync}
            {...notice("rag")}
          />
        </>
      )}
    </div>
  );
}

// ---------------------------------------------------------------------- Thẻ 1: Cào báo
function ChainStatusBox({ chain }: { chain: PipelineChainStatus }) {
  if (chain.stage === "idle") return null;
  const stageText = CHAIN_STAGES[chain.stage];
  const boxCls = chain.stage === "failed" ? "form-error" : chain.stage === "done" ? "form-ok" : "info-box";
  const tagCls = chain.stage === "failed" ? "bad" : chain.stage === "done" ? "ok" : "warn";
  const tagText = chain.stage === "failed" ? "Lỗi" : chain.stage === "done" ? "Hoàn tất" : "Đang chạy";
  const ts = chain.updated_at ?? chain.finished_at ?? chain.started_at;
  return (
    <div className={boxCls} role={chain.stage === "failed" ? "alert" : "status"}>
      <div className="inline" style={{ justifyContent: "space-between", gap: 8 }}>
        <div className="inline" style={{ gap: 8 }}>
          <span className={`tag ${tagCls}`}>{tagText}</span>
          <strong>{stageText}</strong>
        </div>
        {ts && <span className="small muted">Cập nhật {timeAgo(ts)}</span>}
      </div>
      {chain.message && <p className="small" style={{ marginTop: 6 }}>{chain.message}</p>}
      {chain.error && (
        <p className="small" style={{ marginTop: 6, color: "var(--danger)", fontWeight: 600 }}>
          Chi tiết lỗi: {chain.error}
        </p>
      )}
    </div>
  );
}

function CrawlerCard({
  crawler,
  chain,
  notice: saved,
  setNotice: setSaved,
}: { crawler: CrawlerSettings; chain: PipelineChainStatus } & NoticeProps) {
  const save = usePatchCrawlerSchedule();
  const run = useRunCrawler();
  const [enabled, setEnabled] = useState(!!crawler.enabled);
  const [interval, setIntervalMin] = useState(crawler.interval_minutes ?? 30);
  const [sources, setSources] = useState<string[]>(crawler.sources);
  const [autoPipeline, setAutoPipeline] = useState(true);
  const toggle = (s: string) => setSources((cur) => (cur.includes(s) ? cur.filter((x) => x !== s) : [...cur, s]));

  const validSources = sources.filter(isCrawlerSource);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSaved(null);
    save.mutate(
      {
        enabled,
        interval_minutes: interval as 5 | 10 | 15 | 20 | 30 | 60,
        sources: validSources,
      },
      { onSuccess: () => setSaved("Đã lưu lịch cào báo.") },
    );
  };

  const triggerCrawl = () => {
    run.mutate({
      ...(validSources.length > 0 ? { sources: validSources } : {}),
      auto_pipeline: autoPipeline,
    });
  };

  const active = crawler.jobs.find((j) => j.id === crawler.active_job_id);
  const crawlBusy = run.isPending || !!crawler.active_job_id || chain.active;

  return (
    <section aria-labelledby="h-crawler" className="card pad-sm">
      <div className="card-head">
        <h2 id="h-crawler">Cào báo</h2>
        <div className="inline" style={{ gap: 6 }}>
          {chain.active && <span className="tag ok">Đang chạy chuỗi tự động</span>}
          {crawler.reachable ? (
            <span className={`tag ${crawler.enabled ? "ok" : "grey"}`}>{crawler.enabled ? "Đang bật" : "Đang tắt"}</span>
          ) : (
            <span className="tag warn">Dịch vụ không chạy</span>
          )}
        </div>
      </div>
      {!crawler.reachable ? (
        <div className="stack" style={{ gap: 12 }}>
          <p className="form-error" role="alert">{crawler.message ?? "Không kết nối được dịch vụ cào báo."}</p>
          <ChainStatusBox chain={chain} />
        </div>
      ) : (
        <div className="stack" style={{ gap: 14 }}>
          <div className="grid-auto">
            <div className="stat-card">
              <div className="label">Lượt kế tiếp</div>
              <div className="value" style={{ fontSize: 17, marginTop: 4 }}>
                {crawler.enabled ? fmtDateTime(crawler.next_run_at) : "Lịch đang tắt"}
              </div>
            </div>
            <div className="stat-card">
              <div className="label">Lượt đang chạy</div>
              <div className="value" style={{ fontSize: 17, marginTop: 4 }}>
                {active ? `từ ${fmtDateTime(active.started_at ?? active.created_at)}` : crawler.active_job_id ? "Đang chạy" : "Không có"}
              </div>
              {active && (
                <div className="note">
                  {active.sources.length} báo · {fmtInt(active.sources.reduce((a, s) => a + s.inserted, 0))} bài mới
                </div>
              )}
            </div>
          </div>

          <form className="stack" style={{ gap: 12 }} onSubmit={submit}>
            <label className="check">
              <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
              Bật lịch cào tự động
            </label>
            <div className="field-group" style={{ maxWidth: 260 }}>
              <label htmlFor="crawl-interval">Chu kỳ</label>
              <select
                id="crawl-interval"
                className="field"
                value={interval}
                onChange={(e) => setIntervalMin(Number(e.target.value))}
              >
                {crawler.interval_choices.map((m) => (
                  <option key={m} value={m}>{minutesLabel(m)} một lần</option>
                ))}
              </select>
            </div>
            <fieldset className="field-group" style={{ border: 0, padding: 0, margin: 0 }}>
              <legend className="label" style={{ marginBottom: 6 }}>Báo được cào</legend>
              <div className="chips">
                {crawler.all_sources.map((s) => (
                  <label key={s} className="check" style={{ minWidth: 150 }}>
                    <input type="checkbox" checked={sources.includes(s)} onChange={() => toggle(s)} />
                    {sourceName(s)}
                  </label>
                ))}
              </div>
              {!validSources.length && <span className="field-error">Chọn ít nhất một báo.</span>}
            </fieldset>

            <label className="check">
              <input
                type="checkbox"
                checked={autoPipeline}
                onChange={(e) => setAutoPipeline(e.target.checked)}
              />
              Tự động cập nhật dữ liệu &amp; chạy Worker sự kiện (Embedding → Gom cụm → Đặt tên → Tính điểm) ngay sau khi cào xong
            </label>

            <div className="inline">
              <button type="submit" className="btn sm pill solid" disabled={save.isPending || !validSources.length}>
                {save.isPending ? "Đang lưu…" : "Lưu lịch cào"}
              </button>
              <button
                type="button"
                className="btn-ghost sm pill"
                disabled={crawlBusy}
                onClick={triggerCrawl}
              >
                {run.isPending ? "Đang gửi…" : "Cào ngay"}
              </button>
              {validSources.length > 0 && (
                <span className="small muted">Sẽ cào {validSources.length} báo đang chọn</span>
              )}
            </div>
            <StatusLine error={save.error} ok={saved} />
            <StatusLine error={run.error} ok={run.data?.message} />
          </form>

          <ChainStatusBox chain={chain} />

          {crawler.jobs.length > 0 && (
            <div className="table-wrap" tabIndex={0} aria-label="Các lượt cào gần nhất">
              <table className="wide">
                <thead>
                  <tr>
                    <th scope="col">Bắt đầu</th>
                    <th scope="col">Kích hoạt</th>
                    <th scope="col">Trạng thái</th>
                    <th scope="col" className="num">Báo</th>
                    <th scope="col" className="num">Bài mới</th>
                    <th scope="col">Xong lúc</th>
                  </tr>
                </thead>
                <tbody>
                  {crawler.jobs.map((j) => (
                    <tr key={j.id ?? j.created_at ?? ""}>
                      <td className="tnum">{fmtDateTime(j.started_at ?? j.created_at)}</td>
                      <td>
                        {({ manual: "Bấm tay", scheduled: "Theo lịch", catch_up: "Bù lịch" } as Record<string, string>)[j.trigger ?? ""]
                          ?? j.trigger ?? "—"}
                      </td>
                      <td><RunStatus status={j.status ?? "?"} /></td>
                      <td className="num">{j.sources.length}</td>
                      <td className="num">{fmtInt(j.sources.reduce((a, s) => a + s.inserted, 0))}</td>
                      <td className="tnum">{fmtDateTime(j.finished_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------------- Thẻ 2: Worker sự kiện
function WorkerRunsTable({ runs }: { runs: SystemRun[] }) {
  if (!runs.length) return <p className="hint">Chưa có lượt chạy Worker nào được ghi lại.</p>;
  return (
    <div className="table-wrap" tabIndex={0} aria-label="Lịch sử các bước Worker gần nhất">
      <table className="wide">
        <thead>
          <tr>
            <th scope="col">Bắt đầu</th>
            <th scope="col">Bước</th>
            <th scope="col">Trạng thái</th>
            <th scope="col">Thời gian</th>
            <th scope="col">Lỗi</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((r) => (
            <tr key={r.run_id}>
              <td className="tnum">{fmtDateTime(r.started_at)}</td>
              <td>{STEP_DISPLAY[r.step ?? ""] ?? r.step ?? "—"}</td>
              <td><RunStatus status={r.status} /></td>
              <td>{seconds(r.seconds)}</td>
              <td className="small" style={{ color: r.error ? "var(--danger)" : undefined }}>{r.error ?? "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function WorkerCard({ block, notice: saved, setNotice: setSaved }: { block: EventWorkerBlock } & NoticeProps) {
  const save = useSaveEventWorker();
  const runWorker = useRunEventWorker();
  const [draft, setDraft] = useState<EventWorkerSettings>(block.settings);
  const [pendingAction, setPendingAction] = useState<"all" | WorkerStep | null>(null);
  const last = block.last_run;

  const stepMap = new Map<WorkerStep, LiveFlowWorkerStep>();
  for (const s of block.steps_status) {
    stepMap.set(s.step, s);
  }

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSaved(null);
    save.mutate(draft, { onSuccess: () => setSaved("Đã lưu. Worker đọc lại cài đặt trong vòng 30 giây.") });
  };

  const triggerAll = () => {
    setPendingAction("all");
    runWorker.mutate({}, { onSettled: () => setPendingAction(null) });
  };

  const triggerStep = (step: WorkerStep) => {
    setPendingAction(step);
    runWorker.mutate({ steps: [step] }, { onSettled: () => setPendingAction(null) });
  };

  const workerBusy = runWorker.isPending || block.running;
  const headerBadge = block.running
    ? { cls: "ok", label: block.active_step ? `Đang chạy · ${STEP_DISPLAY[block.active_step] ?? block.active_step}` : "Đang chạy" }
    : block.settings.enabled
      ? { cls: "ok", label: "Đang bật" }
      : { cls: "warn", label: "Tạm dừng" };

  return (
    <section aria-labelledby="h-worker" className="card pad-sm">
      <div className="card-head">
        <h2 id="h-worker">Worker sự kiện</h2>
        <span className={`tag ${headerBadge.cls}`}>{headerBadge.label}</span>
      </div>
      <div className="stack" style={{ gap: 14 }}>
        <p className="hint">
          Bài mới trong Postgres → Embedding → Gom cụm giữ mã sự kiện → Đặt tên → Tính điểm xu hướng (<code>make worker</code>).
        </p>

        <div className="grid-auto">
          <div className="stat-card">
            <div className="label">Tiến trình worker</div>
            <div className="value" style={{ fontSize: 17, marginTop: 4 }}>
              {block.worker_alive ? "Đang trực (worker --loop)" : block.running ? "Đang chạy nền theo yêu cầu" : "Không trực nền"}
            </div>
            <div className="note">
              {block.worker_alive
                ? "Tự chạy theo chu kỳ và nhận lệnh chạy ngay"
                : "Vẫn chạy nền được ngay khi bấm nút bên dưới, hoặc bật vòng lặp bằng make worker"}
            </div>
          </div>

          <div className="stat-card">
            <div className="label">Bài chờ Embedding (7 ngày)</div>
            <div className={`value${block.pending_embed > 0 ? " accent" : ""}`}>
              {fmtInt(block.pending_embed)}
            </div>
            <div className="note">
              {block.pending_embed > 0 ? "bài mới chưa tạo vector" : "đã xử lý đủ bài trong 7 ngày qua"}
            </div>
          </div>

          <div className="stat-card">
            <div className="label">Bước chạy gần nhất</div>
            <div className="value" style={{ fontSize: 17, marginTop: 4 }}>
              {last ? timeAgo(last.started_at) : "Chưa có"}
            </div>
            {last && (
              <div className="note">
                {STEP_DISPLAY[last.step ?? ""] ?? last.step ?? "—"} · <RunStatus status={last.status} /> · {seconds(last.seconds)}
              </div>
            )}
            {last?.error && <div className="note" style={{ color: "var(--danger)" }}>{last.error}</div>}
          </div>
        </div>

        <div className="stack" style={{ gap: 8 }}>
          <span className="label">Trạng thái 4 bước mới nhất</span>
          <div className="grid-auto">
            {WORKER_STEP_ORDER.map((stepKey) => {
              const s = stepMap.get(stepKey);
              const ts = s?.finished_at ?? s?.started_at;
              const progressText = s?.running && s.done != null && s.total != null
                ? `${fmtInt(s.done)}/${fmtInt(s.total)}${s.pct != null ? ` (${s.pct.toFixed(0)}%)` : ""}`
                : null;
              return (
                <div key={stepKey} className="stat-card" style={{ padding: "12px 14px" }}>
                  <div className="inline" style={{ justifyContent: "space-between", gap: 6 }}>
                    <span className="label" style={{ color: "var(--ink)" }}>{WORKER_STEP_LABELS[stepKey]}</span>
                    <StepBadge step={s} />
                  </div>
                  {s?.version && <div className="small muted" style={{ marginTop: 4 }}>Phiên bản: {s.version}</div>}
                  <div className="small" style={{ marginTop: 6 }}>
                    {s?.summary ?? progressText ?? (s ? "Chưa có tóm tắt" : "Chưa có dữ liệu chạy")}
                  </div>
                  <div className="note" style={{ marginTop: 4 }}>
                    {ts ? timeAgo(ts) : "—"}
                    {s?.seconds != null ? ` · ${seconds(s.seconds)}` : ""}
                  </div>
                  {s?.error && (
                    <div className="note" style={{ color: "var(--danger)", marginTop: 4 }}>{s.error}</div>
                  )}
                </div>
              );
            })}
          </div>
        </div>

        <div className="stack" style={{ gap: 10 }}>
          <span className="label">Chạy Worker ngay lập tức</span>
          <div className="inline">
            <button
              type="button"
              className="btn sm pill solid"
              disabled={workerBusy}
              onClick={triggerAll}
            >
              {runWorker.isPending && pendingAction === "all" ? "Đang gửi…" : "▶ Chạy toàn bộ luồng Worker ngay"}
            </button>
          </div>
          <div className="inline">
            {WORKER_STEP_BUTTONS.map(({ step, label }) => (
              <button
                key={step}
                type="button"
                className="btn-ghost sm pill"
                disabled={workerBusy}
                onClick={() => triggerStep(step)}
              >
                {runWorker.isPending && pendingAction === step ? "Đang gửi…" : label}
              </button>
            ))}
          </div>
          <StatusLine error={runWorker.error} ok={runWorker.data?.message} />
        </div>

        <form className="stack" style={{ gap: 12 }} onSubmit={submit}>
          <label className="check">
            <input
              type="checkbox"
              checked={draft.enabled}
              onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })}
            />
            Bật worker (bỏ chọn = tạm dừng: tiến trình vẫn sống nhưng bỏ qua các vòng)
          </label>
          <div className="field-group" style={{ maxWidth: 260 }}>
            <label htmlFor="worker-interval">Chu kỳ</label>
            <select
              id="worker-interval"
              className="field"
              value={draft.interval_seconds}
              onChange={(e) =>
                setDraft({ ...draft, interval_seconds: Number(e.target.value) as EventWorkerSettings["interval_seconds"] })
              }
            >
              {block.interval_choices.map((s) => (
                <option key={s} value={s}>{secondsLabel(s)} một vòng</option>
              ))}
            </select>
            {!block.updated_at && (
              <span className="field-hint">
                Chưa lưu lần nào: worker đang dùng {secondsLabel(block.yaml_interval_seconds)} trong <code>configs/pipeline.yaml</code>.
              </span>
            )}
          </div>
          <div className="inline">
            <button type="submit" className="btn sm pill solid" disabled={save.isPending}>
              {save.isPending ? "Đang lưu…" : "Lưu cài đặt"}
            </button>
            {block.updated_at && (
              <span className="small muted">
                Lưu lần cuối {fmtDateTime(block.updated_at)}{block.updated_by ? ` bởi ${block.updated_by}` : ""}
              </span>
            )}
          </div>
          <StatusLine error={save.error} ok={saved} />
        </form>

        <div className="stack" style={{ gap: 8 }}>
          <span className="label">Lịch sử các bước Worker gần nhất</span>
          <WorkerRunsTable runs={block.recent_runs} />
        </div>
      </div>
    </section>
  );
}

// ---------------------------------------------------------------------- Thẻ 3: Đồng bộ RAG
function RunsTable({ runs }: { runs: SystemRun[] }) {
  if (!runs.length) return <p className="hint">Chưa có lần đồng bộ tự động nào được ghi lại.</p>;
  return (
    <div className="table-wrap" tabIndex={0} aria-label="Các lần đồng bộ RAG gần nhất">
      <table className="wide">
        <thead>
          <tr>
            <th scope="col">Bắt đầu</th>
            <th scope="col">Kích hoạt</th>
            <th scope="col">Trạng thái</th>
            <th scope="col" className="num">Bài NER</th>
            <th scope="col" className="num">Chunk mới</th>
            <th scope="col">Thời gian</th>
            <th scope="col">Lỗi</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((r) => {
            const st = r.stats as Record<string, unknown>;
            return (
              <tr key={r.run_id}>
                <td className="tnum">{fmtDateTime(r.started_at)}</td>
                <td>
                  {TRIGGERS[r.trigger ?? ""] ?? r.trigger ?? "—"}
                  {r.reason && RUN_REASONS[r.reason] && r.trigger === "auto" ? (
                    <span className="small muted"> · {RUN_REASONS[r.reason]}</span>
                  ) : null}
                </td>
                <td>
                  <RunStatus status={r.status} />
                  {st.limited === true && <span className="tag grey" style={{ marginLeft: 6 }}>còn lô sau</span>}
                </td>
                <td className="num">{fmtInt(Number(st.ner_articles ?? 0))}</td>
                <td className="num">{fmtInt(Number(st.chunks_inserted ?? 0))}</td>
                <td>{seconds(r.seconds)}</td>
                <td className="small" style={{ color: r.error ? "var(--danger)" : undefined }}>{r.error ?? "—"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function RagCard({ block, notice: saved, setNotice: setSaved }: { block: RagSyncBlock } & NoticeProps) {
  const save = useSaveRagSync();
  const runNow = useRunRagSync();
  const [draft, setDraft] = useState<RagSyncSettings>({
    ...block.settings,
    sync_scope: block.settings.sync_scope ?? "batch",
  });
  const [pendingScope, setPendingScope] = useState<"batch" | "all_new" | null>(null);
  const sched = block.scheduler;
  const maxOk = draft.max_articles_per_run >= 10 && draft.max_articles_per_run <= 1000;
  const batchLimit = maxOk ? draft.max_articles_per_run : block.settings.max_articles_per_run;

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSaved(null);
    save.mutate(draft, {
      onSuccess: () => setSaved("Đã lưu. Bộ lập lịch dùng cài đặt mới ở lần kiểm kế tiếp (≤ 1 phút)."),
    });
  };

  const triggerBatch = () => {
    setPendingScope("batch");
    runNow.mutate(
      { sync_scope: "batch", max_articles: batchLimit },
      { onSettled: () => setPendingScope(null) },
    );
  };

  const triggerAllNew = () => {
    setPendingScope("all_new");
    runNow.mutate(
      { sync_scope: "all_new" },
      { onSettled: () => setPendingScope(null) },
    );
  };

  return (
    <section aria-labelledby="h-rag" className="card pad-sm">
      <div className="card-head">
        <h2 id="h-rag">Đồng bộ RAG (chatbot)</h2>
        <span className={`tag ${block.running ? "ok" : "grey"}`}>{block.running ? "Đang đồng bộ" : "Đang rảnh"}</span>
      </div>
      <div className="stack" style={{ gap: 14 }}>
        <p className="info-box">
          Mỗi lần đồng bộ: BamiBERT nhận diện thực thể bài mới (CPU, có thể vài phút), rồi Qwen trên Modal tạo vector —
          việc này <strong>có thể bật GPU Modal (tốn tiền)</strong>. Trong lúc ghi chỉ mục, chatbot tạm báo “đang đồng bộ”
          và người dùng phải hỏi lại sau ít phút.
        </p>
        {!block.env_enabled && (
          <p className="form-error" role="alert">
            Bộ lập lịch đang tắt bằng biến môi trường <code>RAG_AUTO_SYNC=0</code>: chỉ đồng bộ khi bấm nút đồng bộ ngay.
          </p>
        )}
        <div className="grid-auto">
          <div className="stat-card">
            <div className="label">Bài chờ đồng bộ</div>
            <div className="value accent">{block.pending_articles == null ? "?" : fmtInt(block.pending_articles)}</div>
            {block.without_ner != null && <div className="note">{fmtInt(block.without_ner)} bài chưa có NER</div>}
          </div>
          <div className="stat-card">
            <div className="label">Lần kiểm gần nhất</div>
            <div className="value" style={{ fontSize: 17, marginTop: 4 }}>
              {sched.last_check_at ? timeAgo(sched.last_check_at) : "—"}
            </div>
            <div className="note">
              {sched.last_decision
                ? REASONS[sched.last_decision] ?? sched.last_decision
                : sched.scheduler_running
                  ? "đang khởi động"
                  : "bộ lập lịch không chạy trong tiến trình này"}
              {sched.consecutive_failures ? ` · lỗi liên tiếp ${sched.consecutive_failures} lần` : ""}
            </div>
          </div>
        </div>

        <form className="stack" style={{ gap: 12 }} onSubmit={submit}>
          <div className="field-group">
            <span className="label" id="rag-mode">Chế độ kích hoạt</span>
            <div className="seg" role="group" aria-labelledby="rag-mode">
              {MODES.map((m) => (
                <button
                  key={m.value}
                  type="button"
                  aria-pressed={draft.mode === m.value}
                  onClick={() => setDraft({ ...draft, mode: m.value })}
                >
                  {m.label}
                </button>
              ))}
            </div>
            <span className="field-hint">
              {draft.mode === "after_crawl" && "Sau mỗi lượt cào báo nạp xong vào Postgres (và không còn lượt cào nào đang chạy)."}
              {draft.mode === "interval" && "Đều đặn theo chu kỳ, chỉ khi có bài chờ."}
              {draft.mode === "off" && "Không tự đồng bộ; vẫn bấm đồng bộ ngay bằng tay được."}
            </span>
          </div>

          <div className="field-group">
            <span className="label" id="rag-scope">Phạm vi đồng bộ mặc định</span>
            <div className="seg" role="group" aria-labelledby="rag-scope">
              {SYNC_SCOPES.map((sc) => (
                <button
                  key={sc.value}
                  type="button"
                  aria-pressed={draft.sync_scope === sc.value}
                  onClick={() => setDraft({ ...draft, sync_scope: sc.value })}
                >
                  {sc.label}
                </button>
              ))}
            </div>
            <span className="field-hint">
              {draft.sync_scope === "batch"
                ? "Mỗi lượt đồng bộ tối đa số bài cấu hình bên dưới (bài mới đăng trước); còn bài chờ thì lô sau chạy tiếp."
                : "Đồng bộ toàn bộ mọi bài mới đang chờ trong một lượt duy nhất, không giới hạn số bài mỗi lô."}
            </span>
          </div>

          <div className="grid-auto">
            {draft.mode === "interval" && (
              <div className="field-group">
                <label htmlFor="rag-interval">Chu kỳ</label>
                <select
                  id="rag-interval"
                  className="field"
                  value={draft.interval_minutes}
                  onChange={(e) =>
                    setDraft({ ...draft, interval_minutes: Number(e.target.value) as RagSyncSettings["interval_minutes"] })
                  }
                >
                  {block.interval_choices.map((m) => (
                    <option key={m} value={m}>{minutesLabel(m)} một lần</option>
                  ))}
                </select>
              </div>
            )}
            {draft.sync_scope === "batch" && (
              <div className="field-group">
                <label htmlFor="rag-max">Số bài tối đa mỗi lượt</label>
                <input
                  id="rag-max"
                  className="field"
                  type="number"
                  min={10}
                  max={1000}
                  step={10}
                  value={draft.max_articles_per_run}
                  onChange={(e) => setDraft({ ...draft, max_articles_per_run: Number(e.target.value) })}
                />
                <span className={maxOk ? "field-hint" : "field-error"}>
                  Từ 10 đến 1000; bài mới đăng trước. Còn bài thì lô sau chạy tiếp ngay.
                </span>
              </div>
            )}
            <div className="field-group">
              <label htmlFor="rag-mem">Bỏ qua khi RAM trống dưới (MB)</label>
              <input
                id="rag-mem"
                className="field"
                type="number"
                min={0}
                max={16384}
                step={100}
                value={draft.min_mem_available_mb}
                onChange={(e) => setDraft({ ...draft, min_mem_available_mb: Number(e.target.value) })}
              />
            </div>
          </div>

          <div className="inline">
            <button
              type="submit"
              className="btn sm pill solid"
              disabled={save.isPending || (draft.sync_scope === "batch" && !maxOk)}
            >
              {save.isPending ? "Đang lưu…" : "Lưu cài đặt"}
            </button>
            <button
              type="button"
              className="btn-ghost sm pill"
              disabled={runNow.isPending || block.running || (draft.sync_scope === "batch" && !maxOk)}
              onClick={triggerBatch}
            >
              {runNow.isPending && pendingScope === "batch"
                ? "Đang gửi…"
                : `Đồng bộ theo lô ngay (tối đa ${fmtInt(batchLimit)} bài)`}
            </button>
            <button
              type="button"
              className="btn-ghost sm pill"
              disabled={runNow.isPending || block.running}
              onClick={triggerAllNew}
            >
              {runNow.isPending && pendingScope === "all_new" ? "Đang gửi…" : "Đồng bộ toàn bộ bài mới ngay"}
            </button>
          </div>
          {block.updated_at && (
            <span className="small muted">
              Lưu lần cuối {fmtDateTime(block.updated_at)}{block.updated_by ? ` bởi ${block.updated_by}` : ""}
            </span>
          )}
          <StatusLine error={save.error} ok={saved} />
          <StatusLine error={runNow.error} ok={runNow.data?.message} />
        </form>

        {block.dense_published === false && (
          <p className="form-error" role="alert">
            Tìm kiếm ngữ nghĩa (Qdrant) đang tạm tắt, chatbot chỉ dùng BM25 cho tới lượt đồng bộ thành công.
          </p>
        )}
        {block.last_error && <p className="form-error" role="alert">Lỗi gần nhất: {block.last_error}</p>}
        <RunsTable runs={block.recent_runs} />
      </div>
    </section>
  );
}
