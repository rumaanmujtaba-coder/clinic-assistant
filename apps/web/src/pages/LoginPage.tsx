import { useState, type FormEvent } from "react";
import { Navigate, useLocation, useNavigate } from "react-router";
import { useAuth } from "../auth/AuthProvider";
import { AuthError } from "../auth/api";
import { canAccess, homePath, type Area } from "../auth/roles";
import { useI18n, type MessageKey } from "../i18n/I18nProvider";
import { Button } from "../components/Button";
import { TextInput } from "../components/Field";
import { Header, SkipLink } from "../layouts/Header";

const AREA_OF_PATH: [string, Area][] = [
  ["/patient/", "patient"],
  ["/staff/frontdesk/", "frontdesk"],
  ["/staff/clinician/", "clinician"],
  ["/staff/admin/", "admin"],
  ["/staff/components", "components"],
];

export function LoginPage() {
  const { t } = useI18n();
  const { user, signIn } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<MessageKey | null>(null);
  const [busy, setBusy] = useState(false);

  if (user) return <Navigate to={homePath(user.role)} replace />;

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!username.trim() || !password) {
      setError("login.error.required");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const u = await signIn(username.trim(), password);
      // Return to the page that sent us here only if this role may see it.
      const from = (location.state as { from?: string } | null)?.from;
      const area = from ? AREA_OF_PATH.find(([p]) => from.startsWith(p))?.[1] : undefined;
      navigate(from && area && canAccess(u.role, area) ? from : homePath(u.role), { replace: true });
    } catch (err) {
      setError(
        err instanceof AuthError && err.kind === "invalid"
          ? "login.error.invalid"
          : err instanceof AuthError && err.kind === "locked"
            ? "login.error.locked"
            : "login.error.network",
      );
      setBusy(false);
    }
  }

  return (
    <>
      <SkipLink />
      <Header />
      <main id="main" className="login" tabIndex={-1}>
        <h1>{t("login.title")}</h1>
        <p className="muted">{t("login.intro")}</p>
        <form className="stack" onSubmit={submit} noValidate>
          <TextInput label={t("login.username")} autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} patient dir="ltr" />
          <TextInput label={t("login.password")} kind="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} patient dir="ltr" />
          {error && (
            <p className="field__error" role="alert">
              <span aria-hidden="true">⚠</span> {t(error)}
            </p>
          )}
          <Button type="submit" patient loading={busy}>
            {t("login.submit")}
          </Button>
        </form>
      </main>
    </>
  );
}
