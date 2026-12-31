import type { ReactNode } from "react";
import { useNavigate } from "react-router";
import { useAuth } from "../auth/AuthProvider";
import { useI18n, type MessageKey } from "../i18n/I18nProvider";
import { Button } from "../components/Button";
import { Icon, LogoMark } from "../components/Icon";
import { LanguageToggle, ThemeMenu, ThemeToggle } from "../components/Toggles";

export function Header({ areaKey, children }: { areaKey?: MessageKey; children?: ReactNode }) {
  const { t } = useI18n();
  const { user, signOut } = useAuth();
  const navigate = useNavigate();
  return (
    <header className="app-header glass">
      <span className="app-header__brand">
        <LogoMark />
        {t("app.name")}
        {areaKey && <span className="muted"> · {t(areaKey)}</span>}
      </span>
      <div className="app-header__tools">
        {children}
        <LanguageToggle />
        <ThemeToggle />
        <ThemeMenu />
        {user && (
          <>
            <span className="muted app-header__user" dir="auto">
              {t("common.signedInAs", { name: user.displayName })}
            </span>
            <Button
              variant="ghost"
              icon={<Icon name="signOut" mirror />}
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
