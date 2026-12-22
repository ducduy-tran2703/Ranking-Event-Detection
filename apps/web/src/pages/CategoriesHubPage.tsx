import { Link } from "react-router";
import { useCurrentUser } from "../api/accountQueries";
import { useEventStats } from "../api/queries";
import { EventErrorBox } from "../components/EventBits";
import { Empty, Loading } from "../components/Status";
import { fmtInt } from "../lib/format";
import { useTitle } from "../lib/useTitle";

/** Chuyên mục: danh sách lĩnh vực tin tức → lọc danh sách sự kiện tương ứng. */
export function CategoriesHubPage() {
  useTitle("Chuyên mục");
  const { data: user } = useCurrentUser();
  const isAdmin = user?.role === "admin";
  const stats = useEventStats();
  const max = Math.max(1, ...(stats.data?.chuyen_muc.map((c) => c.n) ?? [1]));

  return (
    <div className="page">
      <div className="page-head rise">
        <h1>Chuyên mục</h1>
        <p>Khám phá các sự kiện nổi bật theo từng lĩnh vực.</p>
        {isAdmin && (
          <p className="admin-panel-bar" role="note">
            <span className="admin-chip">Quản trị</span>
            <span>
              Chuyên mục chính lấy theo chuyên mục phổ biến nhất trong các bài của sự kiện (đã chuẩn hoá giữa các báo, chỉ tính sự kiện ≥ 2 bài).
            </span>
          </p>
        )}
      </div>
      {stats.isPending && <Loading lines={4} h={56} />}
      {stats.error && <EventErrorBox error={stats.error} onRetry={() => stats.refetch()} />}
      {stats.data && stats.data.chuyen_muc.length === 0 && <Empty title="Chưa có chuyên mục nào." />}
      {stats.data && stats.data.chuyen_muc.length > 0 && (
        <ul className="cat-list" data-testid="category-grid">
          {stats.data.chuyen_muc.map((c) => (
            <li key={c.category}>
              <Link to={`/events?category=${encodeURIComponent(c.category)}`}>
                <span className="name">{c.category}</span>
                <span className="n">{fmtInt(c.n)} sự kiện</span>
                <span className="heat"><span style={{ width: `${(c.n / max) * 100}%` }} /></span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
