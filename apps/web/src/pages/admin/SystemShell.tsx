import { NavLink, Outlet, useLocation } from "react-router";

/** Tab Hệ thống: chuyển giữa Luồng & sức khỏe hệ thống trực tiếp và Kiến trúc tổng quan. */
export function SystemShell() {
  const { pathname } = useLocation();
  const isFlowAlias = pathname === "/admin/he-thong/luong" || pathname === "/admin/he-thong/luong/";
  const cls = ({ isActive }: { isActive: boolean }) => (isActive ? "active" : undefined);

  return (
    <div className="page" style={{ gap: 18 }}>
      <nav aria-label="Hệ thống" className="subnav">
        <NavLink
          to="/admin/he-thong"
          end
          className={({ isActive }) => (isActive || isFlowAlias ? "active" : undefined)}
        >
          Luồng &amp; sức khỏe hệ thống
        </NavLink>
        <NavLink to="/admin/he-thong/kien-truc" className={cls}>
          Kiến trúc tổng quan
        </NavLink>
      </nav>
      <Outlet />
    </div>
  );
}
