import { NavLink, Outlet, useLocation } from "react-router";
import { DataStatusBar } from "../../components/DataStatusBar";
import { kho } from "../../lib/routes";
import { useTitle } from "../../lib/useTitle";

const TITLES: [string, string][] = [
  [`${kho.overview}/may-chu`, "Trực tiếp Postgres"],
  [kho.time, "Thời gian"],
  [kho.categories, "Chuyên mục"],
  [kho.articles, "Bài báo"],
  [kho.sources, "Nguồn báo"],
  [`${kho.overview}/gom-cum`, "Trực quan gom cụm"],
  [kho.quality, "Chất lượng"],
];

/** Tab Dữ liệu: toàn bộ thống kê và dữ liệu vận hành đọc từ Postgres. */
export function DataShell() {
  const cls = ({ isActive }: { isActive: boolean }) => (isActive ? "active" : undefined);
  const { pathname } = useLocation();
  const page = TITLES.find(([p]) => pathname.startsWith(p))?.[1] ?? "Tổng quan";
  useTitle(`${page} · Dữ liệu · Quản trị`);

  return (
    <div className="kho fade">
      <nav aria-label="Dữ liệu" className="subnav">
        <NavLink to={kho.overview} end className={cls}>Tổng quan</NavLink>
        <NavLink to={`${kho.overview}/may-chu`} className={cls}>Trực tiếp Postgres</NavLink>
        <NavLink to={kho.time} className={cls}>Thời gian</NavLink>
        <NavLink to={kho.categories} className={cls}>Chuyên mục</NavLink>
        <NavLink to={kho.articles} className={cls}>Bài báo</NavLink>
        <NavLink to={kho.sources} className={cls}>Nguồn báo</NavLink>
        <NavLink to={`${kho.overview}/gom-cum`} className={cls}>Trực quan gom cụm</NavLink>
        <NavLink to={kho.quality} className={cls}>Chất lượng</NavLink>
      </nav>
      <DataStatusBar />
      <Outlet />
    </div>
  );
}
