import { useCurrentUser } from "../api/accountQueries";
import { useFreshness, useMeta, useReload } from "../api/queries";
import { fmtDateTime, fmtInt, timeAgo } from "../lib/format";

/**
 * Thanh trạng thái ở đầu Tab Dữ liệu.
 * Backend giữ bản thống kê trong bộ nhớ (đọc từ Postgres `articles`, hoặc fallback R2/local).
 * Khi crawler nạp bài mới, thanh này tự phát hiện (mỗi 2 phút) và cho phép admin bấm làm mới ngay.
 */
export function DataStatusBar() {
  const meta = useMeta();
  const fresh = useFreshness();
  const reload = useReload();
  const { data: user } = useCurrentUser();
  const admin = user?.role === "admin";               // nạp lại dữ liệu chỉ admin gọi được (máy chủ trả 401/403 cho người khác)

  const dataset = meta.data?.dataset ?? "";
  const isPg = dataset.startsWith("postgres:");
  const sourceLabel = isPg ? "Postgres (articles)" : dataset || "…";
  const stale = fresh.data?.has_newer_data ?? false;
  const loadedAt = fresh.data?.loaded_at ?? meta.data?.loaded_at ?? null;
  const newerLabels = (fresh.data?.newer_files ?? [])
    .map((f) => (f.includes("/") ? f.split("/")[1] : f))
    .filter(Boolean);

  return (
    <div className={`status-bar ${stale ? "stale" : ""}`}>
      <div className="status-info">
        <span className="muted">Nguồn:</span> <code>{sourceLabel}</code>
        {" · "}<strong>{fmtInt(meta.data?.rows)}</strong> bài
        {" · "}nạp lúc {fmtDateTime(loadedAt)} <span className="muted">({timeAgo(loadedAt)})</span>
        {fresh.data && (
          <span className="muted">
            {" · "}kiểm tra {isPg ? "Postgres" : "kho"} {timeAgo(fresh.data.checked_at)}
          </span>
        )}
      </div>

      {stale && (
        <div className="status-warn">
          {isPg ? (
            <>
              ⚠ Postgres có bài mới hơn bản thống kê đang hiển thị
              {newerLabels.length > 0 ? ` (${newerLabels.join(", ")})` : ""}.
            </>
          ) : (
            <>
              ⚠ Trên kho có dữ liệu mới hơn bản đang hiển thị
              {newerLabels.length > 0 ? ` (${newerLabels.join(", ")})` : ""}.
            </>
          )}
        </div>
      )}

      <div className="status-actions">
        {reload.isSuccess && !reload.isPending && (
          <span className="ok">
            ✓ Đã cập nhật {fmtInt(reload.data.rows)} bài trong {reload.data.seconds}s
          </span>
        )}
        {reload.isError && <span className="err">{reload.error.message}</span>}
        {admin && (
          <button
            className={stale ? "primary" : ""}
            disabled={reload.isPending}
            onClick={() => reload.mutate()}
            title={
              isPg
                ? "Đọc lại thống kê mới nhất từ Postgres và đồng bộ sự kiện"
                : "Nạp lại dữ liệu mới nhất từ kho dữ liệu"
            }
          >
            {reload.isPending
              ? isPg
                ? "Đang làm mới…"
                : "Đang cập nhật…"
              : isPg
                ? "⟳ Làm mới từ Postgres"
                : "⟳ Cập nhật dữ liệu"}
          </button>
        )}
      </div>
    </div>
  );
}
