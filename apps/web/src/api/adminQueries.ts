// Hook React Query cho khu quản trị (tách riêng để mã quản trị không vào gói JS ban đầu).
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { adminApi } from "./admin";
import {
  systemApi,
  type CrawlerRunBody,
  type CrawlerScheduleBody,
  type EventWorkerSettings,
  type RagSyncRunBody,
  type RagSyncSettings,
  type WorkerRunBody,
} from "./system";

// ------------------------------------------------------------------ quản trị
export const useAdminUsers = () => useQuery({ queryKey: ["admin", "users"], queryFn: () => adminApi.users() });
export const useAdminFeedback = () => useQuery({ queryKey: ["admin", "feedback"], queryFn: () => adminApi.feedback() });
export const useAdminOutbox = () => useQuery({ queryKey: ["admin", "outbox"], queryFn: () => adminApi.outbox() });
export const useAdminTokens = () => useQuery({ queryKey: ["admin", "tokens"], queryFn: () => adminApi.tokens() });
export function useAdminAction<V, R = unknown>(fn: (v: V) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({ mutationFn: fn, onSettled: () => qc.invalidateQueries({ queryKey: ["admin"] }) });
}

// ------------------------------------------------------------------ cài đặt hệ thống (/admin/cai-dat)
const SYSTEM_KEY = ["admin", "system"] as const;
/** Tự tải lại 4 giây/lần khi có tác vụ đang chạy (cào báo, worker, chuỗi tự động, đồng bộ RAG), 20 giây/lần khi rảnh. */
export const useSystemSettings = () => useQuery({
  queryKey: SYSTEM_KEY,
  queryFn: () => systemApi.settings(),
  refetchInterval: (q) => {
    const d = q.state.data;
    const busy = !!d && (
      d.rag_sync.running
      || !!d.crawler.active_job_id
      || d.event_worker.running
      || !!d.pipeline_chain?.active
    );
    return busy ? 4_000 : 20_000;
  },
});

function useSystemAction<V, R>(fn: (v: V) => Promise<R>, extraKeys: readonly (readonly unknown[])[] = []) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSettled: () => {
      qc.invalidateQueries({ queryKey: SYSTEM_KEY });
      for (const queryKey of extraKeys) {
        qc.invalidateQueries({ queryKey });
      }
    },
  });
}

export const useSaveRagSync = () => useSystemAction((v: RagSyncSettings) => systemApi.saveRagSync(v));
export const useSaveEventWorker = () => useSystemAction((v: EventWorkerSettings) => systemApi.saveEventWorker(v));
export const usePatchCrawlerSchedule = () => useSystemAction((v: CrawlerScheduleBody) => systemApi.patchCrawlerSchedule(v));
export const useRunCrawler = () => useSystemAction(
  (v?: CrawlerRunBody) => systemApi.runCrawler(v ?? { auto_pipeline: true }),
  [["live-flow"], ["live-overview"], ["meta"], ["overview"]],
);
export const useRunRagSync = () => useSystemAction(
  (v?: RagSyncRunBody) => systemApi.runRagSync(v),
  [["live-flow"], ["live-overview"]],
);
export const useRunEventWorker = () => useSystemAction(
  (v?: WorkerRunBody) => systemApi.runEventWorker(v),
  [["live-flow"], ["live-overview"], ["run"], ["events"], ["trending"]],
);
export { adminApi };
