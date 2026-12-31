import { getOperations, type OpsPeriod } from "../../api/admin";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { StatRow } from "../../components/StatRow";
import { Table } from "../../components/Table";
import { UrgencyBadge } from "../frontdesk/shared";
import { AdminPage, Kv, Section, useAdminView, useDuration } from "./shared";

// Operations (Phase 13): today and this week (clinic time, PKT). Counts only; no patient detail.
const ROUTES = ["emergency", "urgent", "review"] as const;

export function OperationsPage() {
  const { t } = useI18n();
  const dur = useDuration();
  const { data, error, busy, load } = useAdminView(getOperations);
  const periods: { key: "today" | "week"; label: MessageKey }[] = [
    { key: "today", label: "admin.ops.today" },
    { key: "week", label: "admin.ops.week" },
  ];

  const counts = (p: OpsPeriod) => [
    { k: "appointments", label: t("admin.ops.appointments"), v: p.appointments.total },
    { k: "booked", label: t("admin.ops.booked"), v: p.appointments.booked },
    { k: "completed", label: t("admin.ops.completed"), v: p.appointments.completed },
    { k: "cancellations", label: t("admin.ops.cancellations"), v: p.cancellations },
    { k: "no_shows", label: t("admin.ops.noShows"), v: p.no_shows },
    { k: "wl_offers", label: t("admin.ops.waitlistOffers"), v: p.waitlist.offers },
    { k: "wl_accepted", label: t("admin.ops.waitlistAccepted"), v: p.waitlist.accepted },
    { k: "chats", label: t("admin.ops.chats"), v: p.chat.conversations },
    { k: "messages", label: t("admin.ops.patientMessages"), v: p.chat.patient_messages },
    { k: "takeovers", label: t("admin.ops.takeovers"), v: p.takeovers },
  ];

  return (
    <AdminPage title="page.admin.operations.title" body="page.admin.operations.body" busy={busy} onRefresh={() => void load()} error={error} generatedAt={data?.generated_at}>
      {data && (
        <>
          <p className="muted">{t("admin.ops.timezone", { tz: data.timezone })}</p>
          <StatRow
            label={t("stats.label")}
            items={[
              { key: "emergency", icon: "flag", label: t("stats.openEmergencies"), n: data.open_escalations.emergency ?? 0, flag: (data.open_escalations.emergency ?? 0) > 0 },
              { key: "appointments", icon: "calendar", label: t("stats.apptsToday"), n: data.today.appointments.total },
              { key: "chats", icon: "chats", label: t("stats.chatsToday"), n: data.today.chat.conversations },
              { key: "noShows", icon: "person", label: t("stats.noShowsToday"), n: data.today.no_shows },
            ]}
          />
          <Section id="ops-open" title={t("admin.ops.openEscalations")}>
            <dl className="kv stats">
              {ROUTES.map((r) => (
                <Kv key={r} label={t(`urgency.${r}` as MessageKey)} testId={`ops-open-${r}`}>
                  <UrgencyBadge level={r} /> <strong>{data.open_escalations[r] ?? 0}</strong>
                </Kv>
              ))}
            </dl>
          </Section>
          <div className="grid-2">
            {periods.map(({ key, label }) => (
              <Section key={key} id={`ops-${key}`} title={t(label)}>
                <dl className="kv stats">
                  {counts(data[key]).map((c) => (
                    <Kv key={c.k} label={c.label} testId={`ops-${key}-${c.k}`}>
                      {c.v}
                    </Kv>
                  ))}
                  {ROUTES.map((r) => (
                    <Kv key={r} label={t("admin.ops.escalationsRoute", { route: t(`urgency.${r}` as MessageKey) })} testId={`ops-${key}-esc-${r}`}>
                      {data[key].escalations[r] ?? 0}
                    </Kv>
                  ))}
                </dl>
              </Section>
            ))}
          </div>
          {periods.map(({ key, label }) => {
            const rows = [...ROUTES, "all" as const].map((r) => ({ route: r, ...data[key].first_action[r] }));
            return (
              <Section key={key} id={`ops-first-${key}`} title={t("admin.ops.firstAction", { period: t(label) })}>
                <Table
                  caption={t("admin.ops.firstAction", { period: t(label) })}
                  rows={rows}
                  rowKey={(r) => r.route}
                  columns={[
                    { key: "route", header: t("admin.col.route"), render: (r) => (r.route === "all" ? t("admin.ops.allRoutes") : <UrgencyBadge level={r.route} />) },
                    { key: "n", header: t("admin.col.escalations"), render: (r) => r.escalations ?? 0 },
                    { key: "actioned", header: t("admin.col.actioned"), render: (r) => r.actioned ?? 0 },
                    { key: "awaiting", header: t("admin.col.awaiting"), render: (r) => r.awaiting ?? 0 },
                    { key: "median", header: t("admin.col.median"), render: (r) => dur(r.median_s) },
                    { key: "p90", header: t("admin.col.p90"), render: (r) => dur(r.p90_s) },
                    { key: "max", header: t("admin.col.max"), render: (r) => dur(r.max_s) },
                  ]}
                />
              </Section>
            );
          })}
          <p className="muted">{t("admin.ops.firstActionDef")}</p>
        </>
      )}
    </AdminPage>
  );
}
