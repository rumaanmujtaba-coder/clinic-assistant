import { Navigate, Outlet, useLocation } from "react-router";
import { useAuth } from "./AuthProvider";
import { canAccess, homePath, type Area } from "./roles";
import { useI18n } from "../i18n/I18nProvider";

// Route guard: signed out → /login; signed in but the wrong role → the user's own home area.
// A patient therefore never renders a staff page, and staff never render another area.
export function RequireArea({ area }: { area: Area }) {
  const { status, user } = useAuth();
  const { t } = useI18n();
  const location = useLocation();
  if (status === "loading") {
    return (
      <p role="status" className="muted page-loading">
        {t("common.loading")}
      </p>
    );
  }
  if (!user) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  if (!canAccess(user.role, area)) return <Navigate to={homePath(user.role)} replace />;
  return <Outlet />;
}
