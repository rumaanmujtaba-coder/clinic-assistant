import { NavLink, Outlet } from "react-router";
import { useI18n } from "../i18n/I18nProvider";
import { Icon } from "../components/Icon";
import { AiDisclosureBar } from "../components/AiDisclosureBar";
import { Header, SkipLink } from "./Header";

// Every patient page renders inside this layout, so the AI disclosure is always visible.
export function PatientLayout() {
  const { t } = useI18n();
  return (
    <>
      <SkipLink />
      <AiDisclosureBar />
      <Header areaKey="area.patient" />
      <div className="patient-shell">
        <nav className="patient-nav" aria-label={t("nav.main")}>
          <ul>
            <li><NavLink to="/patient/chat"><Icon name="chat" />{t("nav.patient.chat")}</NavLink></li>
            <li><NavLink to="/book"><Icon name="calendar" />{t("nav.patient.booking")}</NavLink></li>
          </ul>
        </nav>
        <main id="main" tabIndex={-1}>
          <Outlet />
        </main>
      </div>
    </>
  );
}
