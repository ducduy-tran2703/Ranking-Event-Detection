import { NavLink, Outlet } from "react-router";
import { useCurrentUser } from "../../api/accountQueries";
import { useAdminFeedback } from "../../api/adminQueries";

/** Khu quản trị: đúng 4 tab chính cho admin (Hệ thống, Mô hình, Dữ liệu, Cài đặt); editor chỉ thấy Báo sai. */
export function AdminShell() {
  const { data: user } = useCurrentUser();
  const admin = user?.role === "admin";
  const fb = useAdminFeedback();
  const open = fb.data?.filter((f) => f.status === "open").length ?? 0;
  const cls = ({ isActive }: { isActive: boolean }) => (isActive ? "active" : undefined);
  return (
    <div className="page" style={{ gap: 18 }}>
      <nav aria-label="Khu quản trị" className="tabs">
        {admin ? (
          <>
            <NavLink to="/admin/he-thong" className={cls}>Hệ thống</NavLink>
            <NavLink to="/admin/mo-hinh" className={cls}>Mô hình</NavLink>
            <NavLink to="/admin/du-lieu" className={cls}>Dữ liệu</NavLink>
            <NavLink to="/admin/cai-dat" className={cls}>Cài đặt</NavLink>
          </>
        ) : (
          <NavLink to="/admin/bao-sai" className={cls}>Báo sai{open ? ` (${open})` : ""}</NavLink>
        )}
      </nav>
      <Outlet />
    </div>
  );
}
