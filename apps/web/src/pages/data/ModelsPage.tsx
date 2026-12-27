import type { CSSProperties, ReactNode } from "react";
import type { ModelCardInfo } from "../../api/client";
import { useModelsInfo } from "../../api/queries";
import { ErrorBox, Loading } from "../../components/Status";
import {
  CAVEATS, CLUSTERING, CLUSTERING_AXIS_FROM, CLUSTERING_NOTE, EMB_NOTE, EMBEDDINGS, NAMING, NAMING_NOTE,
  type BarRow,
} from "../../content/models";
import { fmtDec, vnClock } from "../../lib/format";
import { useTitle } from "../../lib/useTitle";

const f3 = (x: number) => fmtDec(x, 3);
const delay = (s: number): CSSProperties => ({ animationDelay: `${s}s` });

const MODEL_STATUS: Record<ModelCardInfo["status"], { label: string; cls: string }> = {
  active: { label: "Đang hoạt động", cls: "ok" },
  ready: { label: "Sẵn sàng", cls: "ok" },
  missing_local: { label: "Chưa tải file cục bộ", cls: "warn" },
  remote: { label: "Dịch vụ Modal", cls: "outline" },
  formula: { label: "Công thức", cls: "grey" },
};

/** Tab Mô hình: toàn bộ 7 mô hình đọc trực tiếp từ configs/*.yaml + số liệu Postgres, kèm kết quả đánh giá. */
export function ModelsPage() {
  useTitle("Mô hình · Quản trị");
  const info = useModelsInfo();

  const eventModels = info.data?.models.filter((m) => m.group === "event_pipeline") ?? [];
  const ragModels = info.data?.models.filter((m) => m.group === "rag_pipeline") ?? [];
  const alternatives = info.data?.alternatives ?? [];

  return (
    <div className="page">
      <div className="page-head rise live-head">
        <div>
          <h1>Mô hình trong hệ thống</h1>
          <p>
            Toàn bộ các mô hình ML và công thức đang cấu hình trong EventRank (đọc trực tiếp từ <code>configs/*.yaml</code>
            {" "}cùng số liệu vận hành trên Postgres), kèm kết quả đánh giá so sánh.
          </p>
        </div>
        {info.data && (
          <div className="live-controls">
            <span className={`tag ${info.data.db_connected ? "ok" : "warn"}`}>
              {info.data.db_connected ? "Đã nối Postgres" : "Chưa nối Postgres"}
            </span>
            <span className="hint tnum" style={{ margin: 0 }}>
              Đọc lúc {vnClock(info.data.generated_at).hhmm}
            </span>
            <button type="button" className="btn-ghost sm" onClick={() => info.refetch()} disabled={info.isFetching}>
              {info.isFetching ? "Đang tải…" : "Tải lại"}
            </button>
          </div>
        )}
      </div>

      {info.isPending && <Loading lines={5} h={42} />}
      {info.error && (
        <ErrorBox
          error={info.error}
          onRetry={() => info.refetch()}
          hint="Không đọc được cấu hình mô hình từ /api/models/info."
        />
      )}

      {info.data && (
        <>
          <ModelGroupSection
            id="h-group-event"
            title="Chuỗi phát hiện & xếp hạng sự kiện"
            subtitle="4 thành phần chạy tự động theo chu kỳ worker trên máy chủ (CPU): embedding bài mới → gom cụm giữ mã sự kiện → đặt tên ngắn bằng ViT5 → tính điểm xu hướng."
            models={eventModels}
            dbConnected={info.data.db_connected}
          />

          <ModelGroupSection
            id="h-group-rag"
            title="Chuỗi Hỏi đáp tin tức — RAG"
            subtitle="3 mô hình phục vụ trích xuất thực thể NER, lập chỉ mục vector Qdrant và sinh câu trả lời có trích dẫn bài báo."
            models={ragModels}
            dbConnected={info.data.db_connected}
          />

          {alternatives.length > 0 && (
            <section aria-labelledby="h-alt" className="card pad-sm rise" style={delay(.12)}>
              <h2 id="h-alt" style={{ fontSize: 17 }}>Cấu hình dự phòng / so sánh</h2>
              <p className="hint" style={{ marginBottom: 10 }}>
                Các mô hình dự phòng hoặc cấu hình đối chứng đang khai báo song song trong hệ thống.
              </p>
              <dl className="sys-dl">
                {alternatives.map((a) => (
                  <div key={a.key}>
                    <dt>{a.label}</dt>
                    <dd>{a.value}</dd>
                  </div>
                ))}
              </dl>
            </section>
          )}
        </>
      )}

      {/* ── Nửa dưới: Kết quả đánh giá & so sánh mô hình ── */}
      <div className="page-head rise" style={{ marginTop: 8 }}>
        <h2 style={{ fontSize: 22 }}>Kết quả đánh giá &amp; so sánh mô hình</h2>
        <p>
          Mỗi con số kèm mốc so sánh; số trong ngoặc vuông là khoảng tin cậy 95% (bootstrap).
        </p>
      </div>

      <section aria-labelledby="h-emb" className="card pad-sm rise" style={delay(.15)}>
        <h2 id="h-emb" style={{ fontSize: 17 }}>1. Embedding: so sánh {EMBEDDINGS.length} mô hình</h2>
        <p className="hint" style={{ marginBottom: 12, maxWidth: "90ch" }}>
          Tập đo 644 cặp bài + 193 cặp khó, không dùng khi huấn luyện. <b>AUC 3&gt;2</b>: phân biệt “cùng sự kiện” với “cùng câu
          chuyện nhưng khác sự kiện”. <b>AP</b>: tìm đúng các cặp cùng sự kiện. Cao hơn là tốt hơn.
        </p>
        <div className="table-wrap" tabIndex={0} aria-label="Bảng so sánh mô hình embedding (cuộn ngang được)">
          <table style={{ minWidth: 860 }}>
            <thead>
              <tr>
                <th scope="col">Mô hình</th><th scope="col" style={{ width: 230 }}>AUC 3&gt;2</th>
                <th scope="col" className="num">AUC 2&gt;1</th><th scope="col" style={{ width: 230 }}>AP</th>
                <th scope="col" className="num">AUC 3&gt;2 khó</th><th scope="col" className="num">AP khó</th>
              </tr>
            </thead>
            <tbody>
              {EMBEDDINGS.map((m) => (
                <tr key={m.name} style={m.used ? { background: "var(--soft)" } : undefined}>
                  <th scope="row" style={{ background: "none", color: "var(--text)", fontSize: 14 }}>
                    <div style={{ fontWeight: 600 }}>{m.name}</div><div className="small muted" style={{ fontWeight: 400 }}>{m.note}</div>
                  </th>
                  <td><MiniBar v={m.auc32} /></td>
                  <td className="num">{f3(m.auc21)}</td>
                  <td><MiniBar v={m.ap} /></td>
                  <td className="num">{f3(m.hardAuc)}</td>
                  <td className="num">{f3(m.hardAp)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="small" style={{ marginTop: 10, color: "var(--body-2)", maxWidth: "95ch" }}>{EMB_NOTE}</p>
      </section>

      <div className="grid-2">
        <section aria-labelledby="h-clu" className="card pad-sm rise" style={delay(.2)}>
          <h2 id="h-clu" style={{ fontSize: 17 }}>2. Gom cụm: B-Cubed F1</h2>
          <p className="hint" style={{ marginBottom: 12 }}>Tập vàng ngày 15/09 (ngưỡng chọn trên 14/09). Trục bắt đầu từ {fmtDec(CLUSTERING_AXIS_FROM, 2)}.</p>
          <Bars rows={CLUSTERING} from={CLUSTERING_AXIS_FROM} />
          <p className="small" style={{ marginTop: 12, color: "var(--body-2)" }}>{CLUSTERING_NOTE}</p>
        </section>
        <section aria-labelledby="h-name" className="card pad-sm rise" style={delay(.25)}>
          <h2 id="h-name" style={{ fontSize: 17 }}>3. Đặt tên: ROUGE-L</h2>
          <p className="hint" style={{ marginBottom: 12 }}>320 sự kiện tập dev, so với tên tham chiếu. Trục bắt đầu từ 0.</p>
          <Bars rows={NAMING} from={0} />
          <p className="small" style={{ marginTop: 12, color: "var(--body-2)" }}>{NAMING_NOTE}</p>
        </section>
      </div>

      <section aria-labelledby="h-caveat" className="info-box rise" style={delay(.3)}>
        <h2 id="h-caveat">Đọc các con số này thế nào</h2>
        <ul>{CAVEATS.map((c) => <li key={c}>{c}</li>)}</ul>
      </section>
    </div>
  );
}

function ModelGroupSection({
  id,
  title,
  subtitle,
  models,
  dbConnected,
}: {
  id: string;
  title: string;
  subtitle: string;
  models: ModelCardInfo[];
  dbConnected: boolean;
}) {
  return (
    <section aria-labelledby={id} className="stack" style={{ gap: 14 }}>
      <div>
        <div className="inline" style={{ gap: 10 }}>
          <h2 id={id} style={{ fontSize: 19 }}>{title}</h2>
          <span className="tag grey">{models.length} mô hình</span>
        </div>
        <p className="hint" style={{ marginTop: 4, maxWidth: "90ch" }}>{subtitle}</p>
      </div>
      <div className="grid-2" style={{ alignItems: "stretch" }}>
        {models.map((m, idx) => (
          <ModelCard key={m.id} model={m} dbConnected={dbConnected} idx={idx} />
        ))}
      </div>
    </section>
  );
}

function ModelCard({
  model: m,
  dbConnected,
  idx,
}: {
  model: ModelCardInfo;
  dbConnected: boolean;
  idx: number;
}) {
  const st = MODEL_STATUS[m.status];
  return (
    <article
      className="card pad-sm rise"
      style={{ ...delay(.04 + idx * .04), display: "flex", flexDirection: "column", gap: 12 }}
    >
      <div className="row-between" style={{ alignItems: "flex-start", gap: 10 }}>
        <div>
          <h3 style={{ fontSize: 16.5, margin: 0 }}>{m.name}</h3>
          <div className="small muted" style={{ marginTop: 2 }}>{m.role}</div>
        </div>
        <span className={`tag ${st.cls}`}>{st.label}</span>
      </div>

      <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
        <div style={{ fontSize: 15, fontWeight: 700, color: "var(--accent-dark)", overflowWrap: "anywhere" }}>
          {m.model_name}
        </div>
        <div className="inline small muted" style={{ gap: 8, flexWrap: "wrap" }}>
          <span>Phiên bản: <code>{m.version}</code></span>
          <span>·</span>
          <span>Runtime: <strong>{m.runtime}</strong></span>
        </div>
        <div className="small muted" style={{ overflowWrap: "anywhere" }}>
          Cấu hình: <code>{m.config_file}</code>
          {m.artifact_path && <> · Trọng số: <code>{m.artifact_path}</code></>}
        </div>
      </div>

      {m.params.length > 0 && (
        <div>
          <div className="small muted" style={{ fontWeight: 700, marginBottom: 4 }}>Tham số từ cấu hình</div>
          <dl className="sys-dl">
            {m.params.map((p) => (
              <div key={p.key}>
                <dt>{p.label}</dt>
                <dd className="tnum">{p.value}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}

      {dbConnected && m.metrics.length > 0 && (
        <div style={{ background: "var(--soft)", borderRadius: "var(--r)", padding: "10px 12px" }}>
          <div className="small" style={{ fontWeight: 700, color: "var(--accent-dark)", marginBottom: 4 }}>
            Số liệu thực tế trên Postgres
          </div>
          <dl className="sys-dl">
            {m.metrics.map((mt) => (
              <div key={mt.key}>
                <dt>{mt.label}</dt>
                <dd className="tnum">{mt.value}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}

      {m.note && (
        <p className="small muted" style={{ margin: "auto 0 0", paddingTop: 4, borderTop: "1px solid var(--line)" }}>
          {m.note}
        </p>
      )}
    </article>
  );
}

function MiniBar({ v }: { v: number }) {
  return (
    <div className="inline" style={{ flexWrap: "nowrap" }}>
      <span className="heat lg" style={{ flex: "1 1 auto" }} aria-hidden="true">
        <span style={{ width: `${Math.round(v * 100)}%`, background: "var(--accent)" }} />
      </span>
      <span className="tnum" style={{ width: 44, textAlign: "right" }}>{f3(v)}</span>
    </div>
  );
}

function Bars({ rows, from, extra }: { rows: BarRow[]; from: number; extra?: ReactNode }) {
  return (
    <ul className="hbars ci">
      {rows.map((r) => (
        <li key={r.name}>
          <span style={{ fontWeight: r.used ? 700 : 400 }}>{r.name}</span>
          <span className="track" aria-hidden="true">
            <span className={`grow${r.used ? "" : " dim"}`} style={{ width: `${Math.max(1, Math.round(((r.value - from) / (1 - from)) * 100))}%` }} />
          </span>
          <span className="val" style={{ textAlign: "left" }}>{f3(r.value)}{r.ci ? ` ${r.ci}` : ""}</span>
        </li>
      ))}
      {extra}
    </ul>
  );
}
