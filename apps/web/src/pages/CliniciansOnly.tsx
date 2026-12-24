import { Link } from "react-router";
import { useAuth } from "../auth/AuthProvider";
import { homePath } from "../auth/roles";
import { useI18n } from "../i18n/I18nProvider";

// D-3 (ADR 0039 §3): a page only clinicians use (the review queue). Another role that opens its
// URL directly sees this one calm notice, and NO request is made to the clinician-only API (so
// there is no row of "forbidden" warnings). The API and the database still refuse them.
export function CliniciansOnly({ standalone = false }: { standalone?: boolean }) {
  const { t } = useI18n();
  const { user } = useAuth();
  const body = (
    <>
      <h1>{t("page.cliniciansOnly.title")}</h1>
      <p>{t("page.cliniciansOnly.body")}</p>
      <Link to={user ? homePath(user.role) : "/login"}>{t("page.notFound.home")}</Link>
    </>
  );
  return standalone ? (
    <main id="main" className="login" data-testid="clinicians-only">
      {body}
    </main>
  ) : (
    <div className="stack fd-page" data-testid="clinicians-only">
      {body}
    </div>
  );
}
