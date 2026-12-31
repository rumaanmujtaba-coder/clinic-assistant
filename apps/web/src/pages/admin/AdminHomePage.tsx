import { useCallback, type CSSProperties } from "react";
import type { DayCounts } from "../../api/admin";
import { HealthBadge } from "../../components/HealthBadge";
import { useLoad } from "../../components/useLoad";
import { Rows, Widget } from "../../components/Widget";
import { fmtDateTime, fmtDay, isolate } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { UrgencyBadge, useStaffToken } from "../frontdesk/shared";
import { readOnce } from "./homeFigures";

const dayTotal = (d: DayCounts) => Object.values(d).reduce<number>((s, v) => s + (typeof v === "number" ? v : 0), 0);

/** Small bars, one per day, one colour. Each bar's value is text for screen readers and on hover; the
 * full table is on the page the card opens. */
function DayBars({ days, label }: { days: DayCounts[]; label: string }) {
  const { lang } = useI18n();
  const max = Math.max(1, ...days.map(dayTotal));
  return (
    <ul className="bars" aria-label={label}>
      {days.map((d) => (
        <li key={d.day} style={{ "--v": dayTotal(d) / max } as CSSProperties}>
          <span className="bars__label"><span className="visually-hidden">{fmtDay(d.day, lang)}: </span>{dayTotal(d)}</span>
        </li>
      ))}
    </ul>
  );
}

// Admin home: tiles from the three dashboard pages. They are three audited views (`admin.view`),
// so this page reads each at most once per sign-in and says when; there is no polling and no refresh.
export function AdminHomePage() {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const ops = useLoad(useCallback(() => readOnce("operations", token), [token]));
  const health = useLoad(useCallback(() => readOnce("health", token), [token]));
  const quality = useLoad(useCallback(() => readOnce("quality", token), [token]));
  const down = (health.data?.services ?? []).filter((s) => s.status === "down" || s.status === "unknown");
  const readAt = [ops, health, quality].map((l) => l.data?.generated_at).filter((v): v is string => Boolean(v)).sort()[0];
  const today = ops.data?.today;
  const days = [...(quality.data?.escalations_by_source ?? [])].sort((a, b) => a.day.localeCompare(b.day)).slice(-14);
  const chain = health.data?.audit_chain;

  const tiles: [MessageKey, number][] = today
    ? [
        ["admin.ops.appointments", today.appointments.total],
        ["admin.ops.chats", today.chat.conversations],
        ["admin.ops.cancellations", today.cancellations],
        ["admin.ops.noShows", today.no_shows],
      ]
    : [];

  return (
    <div className="stack fd-page admin-page">
      <div className="row page-head">
        <h1>{t("home.admin.title")}</h1>
      </div>
      {readAt && <p className="muted">{t("home.admin.asOf", { time: isolate(fmtDateTime(readAt, lang)) })}</p>}
      <div className="bento">
        <Widget to="/staff/admin/operations" icon="operations" title={t("home.admin.today")} state={ops.state} wide testId="w-today">
          <dl className="kv stats">
            {tiles.map(([k, v]) => (
              <div className="kv__row" key={k}>
                <dt>{t(k)}</dt>
                <dd>{v}</dd>
              </div>
            ))}
          </dl>
        </Widget>
        <Widget to="/staff/admin/operations" icon="flag" title={t("admin.ops.openEscalations")} state={ops.state} testId="w-open">
          <Rows>
            {(["emergency", "urgent", "review"] as const).map((r) => (
              <li key={r}>
                <UrgencyBadge level={r} />
                <strong className="tnum">{ops.data?.open_escalations[r] ?? 0}</strong>
              </li>
            ))}
          </Rows>
        </Widget>
        <Widget to="/staff/admin/health" icon="health" title={t("nav.admin.health")} state={health.state} testId="w-health">
          {down.length === 0 ? (
            <p>{t("home.admin.allUp")}</p>
          ) : (
            <Rows>
              {down.slice(0, 4).map((s) => (
                <li key={s.name}>
                  <code dir="ltr">{s.name}</code>
                  <HealthBadge kind={s.status === "down" ? "down" : "unknown"} />
                </li>
              ))}
            </Rows>
          )}
        </Widget>
        <Widget to="/staff/admin/health" icon="audit" title={t("home.admin.chain")} state={health.state} testId="w-chain">
          {chain && (
            <p className="row">
              {chain.result && <HealthBadge kind={chain.result.intact ? "intact" : "broken"} />}
              <HealthBadge kind={chain.state} />
            </p>
          )}
        </Widget>
        <Widget to="/staff/admin/quality" icon="chart" title={t("home.admin.escalations")} state={quality.state} empty={days.length === 0 ? t("home.admin.noDays") : undefined} wide testId="w-quality">
          <DayBars days={days} label={t("home.admin.escalations")} />
          {days.length > 0 && (
            <p className="muted bars__range">
              <bdi>{fmtDay(days[0].day, lang)}</bdi> – <bdi>{fmtDay(days[days.length - 1].day, lang)}</bdi>
            </p>
          )}
        </Widget>
      </div>
    </div>
  );
}
