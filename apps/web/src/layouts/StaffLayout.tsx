import { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router";
import { getAssignedCount } from "../api/escalations";
import { useAuth } from "../auth/AuthProvider";
import { canAccess, canSeePage, homeArea, type Area } from "../auth/roles";
import { Icon } from "../components/Icon";
import { RedFlagCount } from "../components/StatusBadge";
import { useI18n, type MessageKey } from "../i18n/I18nProvider";
import { readPref, writePref } from "../storage";
import { CommandTools, type Command } from "./CommandTools";
import { useDeskCounts } from "./deskCounts";
import { Header, SkipLink } from "./Header";
import { STAFF_NAV, navItems } from "./nav";

export { STAFF_NAV };

const AREA_LABEL: Record<Exclude<Area, "patient">, MessageKey> = {
  frontdesk: "area.frontdesk",
  clinician: "area.clinician",
  admin: "area.admin",
  components: "area.components",
};

export const NAV_KEY = "clinic.nav.v1"; // this browser: is the desktop sidebar folded to icons?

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

// Staff shell: the navigation shows ONLY the signed-in role's own area (+ the gallery). One <nav>:
// a sidebar that folds to icons on a computer, a bottom bar with "More" on a phone (app.css).
export function StaffLayout({ area }: { area: Exclude<Area, "patient"> }) {
  const { t } = useI18n();
  const { user, token } = useAuth();
  const own = user ? homeArea(user.role) : null;
  const all = own && own !== "patient" && own !== "components" ? navItems(own) : [];
  const items = user ? all.filter((i) => canSeePage(user.role, i.to)) : [];
  const assigned = useAssignedCount(user?.role === "clinician", token);
  const desk = useDeskCounts(user?.role === "front_desk", token);
  const [folded, setFolded] = useState(() => readPref(NAV_KEY) === "folded");
  const [more, setMore] = useState(false);
  const gallery = Boolean(user && canAccess(user.role, "components"));

  const count: Record<string, { n: number; label: MessageKey } | undefined> = {
    "/staff/frontdesk/conversations": { n: desk.chats, label: "nav.count.chats" },
    "/staff/frontdesk/callbacks": { n: desk.callbacks, label: "nav.count.callbacks" },
  };
  const commands: Command[] = [
    ...items.map((i) => ({ to: i.to, label: t(i.label), icon: i.icon })),
    ...(gallery ? [{ to: "/staff/components", label: t("area.components"), icon: "components" as const }] : []),
  ];

  return (
    <>
      <SkipLink />
      <Header areaKey={AREA_LABEL[area]}>
        <CommandTools commands={commands} patientLookup={user?.role === "front_desk"} />
      </Header>
      <div className="staff-shell" data-folded={folded || undefined}>
        <nav className="staff-nav" aria-label={t("nav.main")} data-more={more || undefined}>
          <button
            type="button"
            className="staff-nav__fold"
            aria-expanded={!folded}
            title={t(folded ? "nav.expand" : "nav.collapse")}
            onClick={() => {
              writePref(NAV_KEY, folded ? "open" : "folded");
              setFolded(!folded);
            }}
          >
            <Icon name={folded ? "expand" : "collapse"} mirror />
            <span className="staff-nav__text">{t(folded ? "nav.expand" : "nav.collapse")}</span>
          </button>
          <ul onClick={() => setMore(false)}>
            {items.map((i) => {
              const c = count[i.to];
              return (
                <li key={i.to}>
                  <NavLink to={i.to} title={folded ? t(i.label) : undefined}>
                    <Icon name={i.icon} />
                    <span className="staff-nav__text">{t(i.label)}</span>
                    {i.to === "/staff/frontdesk/queue" && desk.redFlags > 0 && (
                      <span className="nav-flag" data-testid="nav-red-flag">
                        <RedFlagCount n={desk.redFlags} />
                      </span>
                    )}
                    {c && c.n > 0 && (
                      <span className="nav-count" data-testid="nav-count">
                        <span aria-hidden="true">{c.n}</span>
                        <span className="visually-hidden">{t(c.label, { n: c.n })}</span>
                      </span>
                    )}
                    {i.to === "/staff/clinician/escalations" && assigned > 0 && (
                      <span className="nav-count" data-testid="nav-assigned-count">
                        <span aria-hidden="true">{assigned}</span>
                        <span className="visually-hidden">{t("esc.nav.assigned", { n: assigned })}</span>
                      </span>
                    )}
                  </NavLink>
                </li>
              );
            })}
          </ul>
          {gallery && (
            <div className="staff-nav__tools" onClick={() => setMore(false)}>
              <p className="staff-nav__heading">{t("nav.staff.tools")}</p>
              <ul>
                <li>
                  <NavLink to="/staff/components" title={folded ? t("area.components") : undefined}>
                    <Icon name="components" />
                    <span className="staff-nav__text">{t("area.components")}</span>
                  </NavLink>
                </li>
              </ul>
            </div>
          )}
          <button type="button" className="staff-nav__more" aria-expanded={more} onClick={() => setMore((m) => !m)}>
            <Icon name={more ? "close" : "more"} />
            <span>{t(more ? "nav.less" : "nav.more")}</span>
          </button>
        </nav>
        <main id="main" className="staff-main" tabIndex={-1}>
          <Outlet />
        </main>
      </div>
    </>
  );
}
