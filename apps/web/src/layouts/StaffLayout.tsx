import { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router";
import { getAssignedCount } from "../api/escalations";
import { useAuth } from "../auth/AuthProvider";
import { canAccess, canSeePage, homeArea, type Area } from "../auth/roles";
import { useI18n, type MessageKey } from "../i18n/I18nProvider";
import { Header, SkipLink } from "./Header";

export const STAFF_NAV: Record<Exclude<Area, "patient" | "components">, { to: string; label: MessageKey }[]> = {
  frontdesk: [
    { to: "/staff/frontdesk/queue", label: "nav.frontdesk.queue" },
    { to: "/staff/frontdesk/conversations", label: "nav.frontdesk.conversations" },
    { to: "/staff/frontdesk/schedule", label: "nav.frontdesk.schedule" },
    { to: "/staff/frontdesk/waitlist", label: "nav.frontdesk.waitlist" },
    { to: "/staff/frontdesk/messages", label: "nav.frontdesk.messages" },
    { to: "/staff/frontdesk/callbacks", label: "nav.frontdesk.callbacks" },
    { to: "/staff/frontdesk/patients", label: "nav.frontdesk.patients" },
    { to: "/staff/frontdesk/outbox", label: "nav.frontdesk.outbox" },
  ],
  clinician: [
    { to: "/staff/clinician/reviews", label: "nav.clinician.reviews" },
    { to: "/staff/clinician/triage", label: "nav.clinician.triage" },
    { to: "/staff/clinician/qa", label: "nav.clinician.qa" },
    { to: "/staff/clinician/escalations", label: "nav.clinician.escalations" },
  ],
  admin: [
    { to: "/staff/admin/operations", label: "nav.admin.operations" },
    { to: "/staff/admin/health", label: "nav.admin.health" },
    { to: "/staff/admin/quality", label: "nav.admin.quality" },
    { to: "/staff/admin/audit", label: "nav.admin.audit" },
    { to: "/staff/admin/templates", label: "nav.admin.templates" },
  ],
};

const AREA_LABEL: Record<Exclude<Area, "patient">, MessageKey> = {
  frontdesk: "area.frontdesk",
  clinician: "area.clinician",
  admin: "area.admin",
  components: "area.components",
};

// "Assigned to me" badge on the clinician's Escalations link (owner items E-y / E-z): the count of
// OPEN escalations whose latest named assignee is the signed-in clinician. A failed fetch shows no
// badge (the page itself lists everything).
function useAssignedCount(enabled: boolean, token: string | null): number {
  const [n, setN] = useState(0);
  useEffect(() => {
    if (!enabled || !token) return;
    let live = true;
    const load = () =>
      getAssignedCount(token).then(
        (r) => live && setN(r.count),
        () => live && setN(0),
      );
    void load();
    const h = window.setInterval(() => void load(), 30_000);
    return () => {
      live = false;
      window.clearInterval(h);
    };
  }, [enabled, token]);
  return enabled ? n : 0;
}

// Staff shell: the navigation shows ONLY the signed-in role's own area (+ the gallery).
export function StaffLayout({ area }: { area: Exclude<Area, "patient"> }) {
  const { t } = useI18n();
  const { user, token } = useAuth();
  const own = user ? homeArea(user.role) : null;
  const all = own && own !== "patient" && own !== "components" ? STAFF_NAV[own] : [];
  const items = user ? all.filter((i) => canSeePage(user.role, i.to)) : [];
  const assigned = useAssignedCount(user?.role === "clinician", token);
  return (
    <>
      <SkipLink />
      <Header areaKey={AREA_LABEL[area]} />
      <div className="staff-shell">
        <nav className="staff-nav" aria-label={t("nav.main")}>
          <ul>
            {items.map((i) => (
              <li key={i.to}>
                <NavLink to={i.to}>
                  {t(i.label)}
                  {i.to === "/staff/clinician/escalations" && assigned > 0 && (
                    <span className="badge badge--accent nav-count" data-testid="nav-assigned-count">
                      <span aria-hidden="true">{assigned}</span>
                      <span className="visually-hidden">{t("esc.nav.assigned", { n: assigned })}</span>
                    </span>
                  )}
                </NavLink>
              </li>
            ))}
          </ul>
          {user && canAccess(user.role, "components") && (
            <>
              <p className="staff-nav__heading">{t("nav.staff.tools")}</p>
              <ul>
                <li><NavLink to="/staff/components">{t("area.components")}</NavLink></li>
              </ul>
            </>
          )}
        </nav>
        <main id="main" className="staff-main" tabIndex={-1}>
          <Outlet />
        </main>
      </div>
    </>
  );
}
