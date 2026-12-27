import { useFiles, useFreshness, useMeta } from "../api/queries";
import { Card } from "../components/Card";
import { ErrorBox, Loading } from "../components/Status";
import { ageHours, fmtDateTime, fmtMB, timeAgo } from "../lib/format";

export function SourcesPage() {
  const meta = useMeta();
  const files = useFiles();
  const fresh = useFreshness();
  if (files.isPending) return <Loading />;
  if (files.error) return <ErrorBox error={files.error} />;

  const isPg = meta.data?.dataset?.startsWith("postgres:") ?? false;
  const newer = new Set(fresh.data?.newer_files ?? []);
  const rows = files.data.filter((f) => isPg || f.size_bytes > 0);

  return (
    <>
      <h1>{isPg ? "Nguồn báo" : "Nguồn dữ liệu"}</h1>
      <Card
        title={isPg ? "Dữ liệu đang hiển thị so với Postgres" : "Dữ liệu đang hiển thị so với kho"}
        hint={
          isPg
            ? "Backend giữ bản thống kê trong bộ nhớ, đọc từ bảng articles trên Postgres. Khi crawler nạp thêm bài mới, bấm làm mới ở thanh trạng thái phía trên để cập nhật ngay."
            : "Backend giữ một bản sao trong bộ nhớ, nạp từ kho dữ liệu. Khi kho có file mới thì bản sao cũ đi."
        }
      >
        <dl className="fields">
          <dt>Nạp vào bộ nhớ lúc</dt>
          <dd>{fmtDateTime(fresh.data?.loaded_at)} ({timeAgo(fresh.data?.loaded_at)})</dd>
          <dt>{isPg ? "Bài mới nhất trong Postgres" : "File trên kho sửa gần nhất"}</dt>
          <dd>{fmtDateTime(fresh.data?.remote_latest_modified)}</dd>
          <dt>Tình trạng</dt>
          <dd>
            {fresh.data?.has_newer_data ? (
              <span className="badge warn">
                {isPg
                  ? 'Có bài mới hơn — bấm "Làm mới từ Postgres" ở trên'
                  : 'Có dữ liệu mới hơn — bấm "Cập nhật dữ liệu" ở trên'}
              </span>
            ) : (
              <span className="badge ok">Đang dùng bản mới nhất</span>
            )}
          </dd>
        </dl>
      </Card>
      <Card
        title={isPg ? "Tình trạng nguồn báo trong Postgres" : "File trên kho"}
        hint={
          isPg
            ? "Nguồn lâu không có bài mới nghĩa là crawler của báo đó có thể đã ngừng chạy hoặc bị chặn."
            : "File lâu không được cập nhật nghĩa là crawler của báo đó có thể đã ngừng chạy."
        }
      >
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>{isPg ? "Nguồn / bảng" : "File"}</th>
                <th className="num">{isPg ? "Dung lượng văn bản" : "Dung lượng"}</th>
                <th>{isPg ? "Cập nhật gần nhất" : "Sửa lần cuối"}</th>
                <th>Độ tươi</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map((f) => {
                const h = ageHours(f.last_modified);
                const cls = h > 72 ? "bad" : h > 24 ? "warn" : "ok";
                return (
                  <tr key={f.key}>
                    <td><code>{f.key}</code></td>
                    <td className="num">{fmtMB(f.size_bytes)}</td>
                    <td>{fmtDateTime(f.last_modified)}</td>
                    <td><span className={`badge ${cls}`}>{timeAgo(f.last_modified)}</span></td>
                    <td>{newer.has(f.key) && <span className="badge warn">chưa nạp</span>}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </Card>
    </>
  );
}
