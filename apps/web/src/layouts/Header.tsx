import { useNavigate } from "react-router";
import { useAuth } from "../auth/AuthProvider";
import { useI18n, type MessageKey } from "../i18n/I18nProvider";
import { Button } from "../components/Button";
import { LanguageToggle, ThemeToggle } from "../components/Toggles";

export function Header({ areaKey }: { areaKey?: MessageKey }) {
  const { t } = useI18n();
  const { user, signOut } = useAuth();
  const navigate = useNavigate();
  return (
    <header className="app-header">
      <span className="app-header__brand">
        <span className="app-header__mark" aria-hidden="true" />
        {t("app.name")}
        {areaKey && <span className="muted"> · {t(areaKey)}</span>}
      </span>
      <div className="app-header__tools">
        <LanguageToggle />
        <ThemeToggle />
        {user && (
          <>
            <span className="muted" dir="auto">
              {t("common.signedInAs", { name: user.displayName })}
            </span>
            <Button
              variant="ghost"
              onClick={async () => {
                await signOut();
                navigate("/login", { replace: true });
              }}
            >
              {t("common.signOut")}
            </Button>
          </>
        )}
      </div>
    </header>
  );
}

export function SkipLink() {
  const { t } = useI18n();
  return (
    <a className="skip-link" href="#main">
      {t("app.skipToContent")}
    </a>
  );
}
