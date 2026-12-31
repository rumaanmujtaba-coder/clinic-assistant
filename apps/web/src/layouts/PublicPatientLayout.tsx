import { useState } from "react";
import { NavLink, Outlet } from "react-router";
import { useI18n } from "../i18n/I18nProvider";
import { AiDisclosureBar } from "../components/AiDisclosureBar";
import { AlertBanner } from "../components/AlertBanner";
import { Button } from "../components/Button";
import { Icon } from "../components/Icon";
import { StatusBadge } from "../components/StatusBadge";
import { ClinicPhone } from "../patient/ClinicPhone";
import { DegradedBanner } from "../patient/DegradedBanner";
import { PatientSessionProvider, usePatientSession } from "../patient/PatientSession";
import { Header, SkipLink } from "./Header";

// Public patient shell for web booking (/book): no staff or patient login needed. Like
// PatientLayout it always shows the AI disclosure bar and the language/theme toggles, and on
// every page the degraded banner when the assistant is limited (GET /public/status).
export function PublicPatientLayout() {
  return (
    <PatientSessionProvider>
      <PublicShell />
    </PatientSessionProvider>
  );
}

function PublicShell() {
  const { t } = useI18n();
  const { token, logout } = usePatientSession();
  const [contact, setContact] = useState(false);
  return (
    <>
      <SkipLink />
      <AiDisclosureBar onHuman={() => setContact(true)} />
      <Header areaKey="area.booking" />
      <div className="patient-shell">
        <nav className="patient-nav" aria-label={t("nav.main")}>
          <ul>
            <li><NavLink to="/book" end><Icon name="calendar" />{t("nav.book.find")}</NavLink></li>
            <li><NavLink to="/book/appointments"><Icon name="appointments" />{t("nav.book.appointments")}</NavLink></li>
            <li><NavLink to="/book/waitlist"><Icon name="hourglass" />{t("nav.book.waitlist")}</NavLink></li>
            <li><NavLink to="/book/chat"><Icon name="chat" />{t("nav.book.chat")}</NavLink></li>
            <li><NavLink to="/call"><Icon name="phone" />{t("nav.book.call")}</NavLink></li>
          </ul>
        </nav>
        <main id="main" tabIndex={-1} className="stack">
          <DegradedBanner />
          {contact && (
            <div data-testid="contact-banner">
              <AlertBanner kind="info" title={t("book.contact.title")}>
                {t("book.contact.body")} <ClinicPhone />
              </AlertBanner>
            </div>
          )}
          {token && (
            <div className="row session-bar">
              <StatusBadge kind="verified" />
              <Button variant="ghost" patient onClick={() => void logout()}>
                {t("book.session.end")}
              </Button>
            </div>
          )}
          <Outlet />
        </main>
      </div>
    </>
  );
}
