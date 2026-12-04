import { Link } from "react-router";
import { useAuth } from "../auth/AuthProvider";
import { homePath } from "../auth/roles";
import { useI18n } from "../i18n/I18nProvider";

export function NotFound() {
  const { t } = useI18n();
  const { user } = useAuth();
  return (
    <main id="main" className="login">
      <h1>{t("page.notFound.title")}</h1>
      <p>{t("page.notFound.body")}</p>
      <Link to={user ? homePath(user.role) : "/login"}>{t("page.notFound.home")}</Link>
    </main>
  );
}
