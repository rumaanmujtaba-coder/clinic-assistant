import { useCallback, useEffect, useState, type ReactNode } from "react";
import type { SnapshotInfo } from "../../api/admin";
import { fmtDateTime } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { Button } from "../../components/Button";
import { Icon } from "../../components/Icon";
import { CodeTip } from "../../components/Reasons";
import { templateName, words } from "../../templates";
import { HealthBadge } from "../../components/HealthBadge";
import { ErrorText, staffErrorKey, useStaffToken } from "../frontdesk/shared";

// Shared pieces of the admin dashboard pages (Phase 13). Read-only views: no page here changes
// anything; every load is one audited GET (`admin.view`).

export function useAdminView<T>(fetcher: (tok: string | null) => Promise<T>) {
  const token = useStaffToken();
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    setBusy(true);
    try {
      setData(await fetcher(token));
      setError(null);
    } catch (err) {
      setError(staffErrorKey(err));
    } finally {
      setBusy(false);
    }
  }, [fetcher, token]);
  useEffect(() => {
    void load();
  }, [load]);
  return { data, error, busy, load };
}

export function AdminPage({ title, body, busy, onRefresh, error, generatedAt, children }: {
  title: MessageKey;
  body: MessageKey;
  busy: boolean;
  onRefresh: () => void;
  error: MessageKey | null;
  generatedAt?: string;
  children?: ReactNode;
}) {
  const { t, lang } = useI18n();
  return (
    <div className="stack fd-page admin-page">
      <div className="row page-head">
        <h1>{t(title)}</h1>
        <Button variant="secondary" icon={<Icon name="refresh" />} loading={busy} onClick={onRefresh}>
          {t("fd.refresh")}
        </Button>
      </div>
      <p className="muted">{t(body)}</p>
      {generatedAt && (
        <p className="muted" data-testid="admin-generated">
          {t("admin.generatedAt", { time: fmtDateTime(generatedAt, lang) })}
        </p>
      )}
      <ErrorText k={error} />
      {children}
    </div>
  );
}

export function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section className="card stack" aria-labelledby={`${id}-h`} data-testid={id}>
      <h2 id={`${id}-h`} className="card__title">{title}</h2>
      {children}
    </section>
  );
}

export function Kv({ label, children, testId }: { label: string; children: ReactNode; testId?: string }) {
  return (
    <div className="kv__row" data-testid={testId}>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

/** A code in plain words, the raw code in its tooltip. `group`: "svc" (services and endpoints),
 * "tpl" (templates) or "code" (states, reasons, actions). An unknown code keeps its own words. */
export function AdminCode({ group, code }: { group: "svc" | "tpl" | "code"; code: string }) {
  const { t, tOr } = useI18n();
  const http = /^http_(\d+)$/.exec(code);
  const text = group === "tpl" ? templateName(code, t) : http ? t("code.http", { n: http[1] }) : tOr(`${group}.${code}`, words(code));
  return <CodeTip text={text} codes={[code]} />;
}

/** A number, or an em dash for "not measured" (never 0 for a missing value). */
export function num(v: number | null | undefined, digits = 0): string {
  return v === null || v === undefined ? "—" : v.toFixed(digits);
}

export function useDuration() {
  const { t } = useI18n();
  return (s: number | null | undefined): string => {
    if (s === null || s === undefined) return "—";
    if (s < 120) return t("admin.unit.seconds", { n: Math.round(s) });
    if (s < 7200) return t("admin.unit.minutes", { n: Math.round(s / 60) });
    return t("admin.unit.hours", { n: (s / 3600).toFixed(1) });
  };
}

/** The operator snapshot behind audit-derived figures: its state, age and refresh command. */
export function SnapshotNotice({ snap, testId }: { snap: SnapshotInfo; testId?: string }) {
  const { t, lang } = useI18n();
  const dur = useDuration();
  return (
    <div className="note stack-tight" data-testid={testId}>
      <span className="row">
        <span>{t("admin.snapshot.label")}</span>
        <HealthBadge kind={snap.state} />
        {snap.generated_at && (
          <span className="muted">
            {t("admin.snapshot.taken", { time: fmtDateTime(snap.generated_at, lang), age: dur(snap.age_s) })}
          </span>
        )}
      </span>
      {snap.state !== "fresh" && <span>{t(`admin.snapshot.${snap.state}` as MessageKey)}</span>}
      <span>
        {t("admin.snapshot.refresh")} <code dir="ltr">{snap.refresh_command}</code>
      </span>
    </div>
  );
}
