import { getAiQuality, type DayCounts, type EvalRow } from "../../api/admin";
import { fmtDay, fmtDayShort } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { StatRow } from "../../components/StatRow";
import { Table, type Column } from "../../components/Table";
import { RecordList, type RecordColumn } from "../../components/RecordList";
import { useList } from "../../components/useList";
import { When } from "../../components/When";
import { words } from "../../templates";
import { AdminCode, AdminPage, Kv, Section, SnapshotNotice, num, useAdminView } from "./shared";

// AI quality (Phase 13): escalations by source, guard B flags, fail-safe hand-offs, templates,
// the latest eval headline (clean results first; post-hoc ones labelled). Counts and labels
// only; per-decision audit figures come from the operator snapshot, shown with its age.
const SOURCES = ["rules", "classifier", "uncertainty", "guard"] as const;
const REASONS = ["timeout", "queue_full", "unavailable", "guard_flag", "error", "other"] as const;

const n = (row: DayCounts, k: string): number => (typeof row[k] === "number" ? (row[k] as number) : 0);

function DayTable({ caption, rows, keys, label }: { caption: string; rows: DayCounts[]; keys: readonly string[]; label: (k: string) => string }) {
  const { t, lang } = useI18n();
  const cols: Column<DayCounts>[] = [
    { key: "day", header: t("admin.col.day"), render: (r) => <bdi className="nowrap" title={fmtDay(r.day, lang)}>{fmtDayShort(r.day, lang)}</bdi>, sortValue: (r) => r.day },
    ...keys.map((k) => ({ key: k, header: label(k), render: (r: DayCounts) => n(r, k), sortValue: (r: DayCounts) => n(r, k) })),
    { key: "total", header: t("admin.col.total"), render: (r) => keys.reduce((s, k) => s + n(r, k), 0) },
  ];
  return <Table caption={caption} rows={[...rows].reverse()} rowKey={(r) => r.day} columns={cols} />;
}

function EvalTable({ rows }: { rows: EvalRow[] }) {
  const { t } = useI18n();
  const { shown, toolbar, nothing } = useList(rows, {
    text: (r) => `${r.id} ${r.name ?? ""} ${r.dataset ?? ""}`,
    searchLabel: t("admin.q.search"),
    filters: [
      { key: "kind", label: t("admin.col.resultKind"), get: (r) => (r.post_hoc ? "post" : "clean"), name: (v) => t(v === "post" ? "admin.q.postHoc" : "admin.q.clean") },
      { key: "status", label: t("admin.col.status"), get: (r) => r.status ?? null, name: words },
    ],
  });
  return (
    <>
      {toolbar}
      {shown.length === 0 ? nothing : (
        <RecordList
          caption={t("admin.q.evalTable")}
          rows={shown}
          rowKey={(r) => `${r.id}|${r.dataset}|${r.result_label}|${r.value}|${r.n}`}
          columns={[
            { key: "name", line: 1, header: t("admin.col.name"), render: (r) => <span dir="ltr">{r.name ?? r.id}</span> },
            {
              key: "kind",
              line: 1,
              header: t("admin.col.resultKind"),
              render: (r) =>
                r.post_hoc ? (
                  <span className="badge badge--warning" data-testid="eval-posthoc">
                    <span className="badge__icon" aria-hidden="true">◔</span>
                    <span className="badge__text">{t("admin.q.postHoc")}</span>
                  </span>
                ) : (
                  <span className="badge" data-testid="eval-clean">
                    <span className="badge__icon" aria-hidden="true">●</span>
                    <span className="badge__text">{t("admin.q.clean")}</span>
                  </span>
                ),
            },
            { key: "id", line: 2, header: t("admin.col.metric"), render: (r) => <code dir="ltr" className="nowrap">{r.id}</code> },
            { key: "dataset", line: 2, header: t("admin.col.dataset"), render: (r) => (r.dataset ? <code dir="ltr">{r.dataset}</code> : null) },
            { key: "n", line: 2, header: t("admin.col.n"), render: (r) => <bdi className="nowrap" dir="ltr">n = {num(r.n)}</bdi> },
            { key: "ci", line: 2, header: t("admin.col.ci"), render: (r) => (r.ci95_wilson ? <>{t("admin.col.ci")}: <bdi className="nowrap">{num(r.ci95_wilson[0], 3)}–{num(r.ci95_wilson[1], 3)}</bdi></> : null) },
            { key: "target", line: 2, header: t("admin.col.target"), render: (r) => (r.target ? <>{t("admin.col.target")}: <bdi dir="ltr">{r.target}</bdi></> : null) },
            { key: "status", line: 2, header: t("admin.col.status"), render: (r) => (r.status ? <AdminCode group="code" code={r.status} /> : null) },
            { key: "value", line: "end", header: t("admin.col.value"), render: (r) => <bdi className="rec__figure">{num(r.value, 3)}</bdi> },
          ]}
        />
      )}
    </>
  );
}

const tplColumn = <R extends { key: string; version: number }>(header: string): RecordColumn<R> => ({
  key: "key", line: 1, header, render: (r) => <><AdminCode group="tpl" code={r.key} /> <bdi className="muted" dir="ltr">v{r.version}</bdi></>,
});

export function QualityPage() {
  const { t, tOr } = useI18n();
  const { data, error, busy, load } = useAdminView(getAiQuality);
  const snap = data?.from_audit_snapshot;
  const inboundLabels = snap?.inbound_checked_by_day
    ? [...new Set(snap.inbound_checked_by_day.flatMap((r) => Object.keys(r).filter((k) => k !== "day")))].sort()
    : [];

  return (
    <AdminPage title="page.admin.quality.title" body="page.admin.quality.body" busy={busy} onRefresh={() => void load()} error={error} generatedAt={data?.generated_at}>
      {data && snap && (
        <>
          <p className="muted">{t("admin.q.window", { days: data.window.days })}</p>

          <StatRow
            label={t("stats.label")}
            items={[
              { key: "failsafe", icon: "taken", label: t("admin.q.failsafe"), n: Object.values(data.failsafe_handoffs.totals).reduce((a, b) => a + (b ?? 0), 0), sub: t("admin.q.window", { days: data.window.days }) },
              { key: "effective", icon: "templates", label: t("stats.templatesInEffect"), n: data.templates.effective },
              { key: "overrides", icon: "review", label: t("stats.guardOverrides"), n: data.templates.overrides.length },
            ]}
          />
          <Section id="q-escalations" title={t("admin.q.escalationsBySource")}>
            <DayTable caption={t("admin.q.escalationsBySource")} rows={data.escalations_by_source} keys={SOURCES} label={(k) => t(`admin.source.${k}` as MessageKey)} />
          </Section>

          <Section id="q-guard" title={t("admin.q.guardFlags")}>
            <DayTable caption={t("admin.q.guardFlags")} rows={data.guard_b_flags as DayCounts[]} keys={["unsafe", "controversial"]} label={(k) => t(`admin.label.${k}` as MessageKey)} />
            <dl className="kv">
              {Object.entries(data.guard_b_flag_actions).map(([k, v]) => (
                <Kv key={k} label={t("admin.q.flagAction")}>
                  <AdminCode group="code" code={k} />: {v}
                </Kv>
              ))}
            </dl>
          </Section>

          <Section id="q-failsafe" title={t("admin.q.failsafe")}>
            <dl className="kv">
              {REASONS.map((r) => (
                <Kv key={r} label={t(`admin.reason.${r}` as MessageKey)} testId={`q-failsafe-${r}`}>
                  {data.failsafe_handoffs.totals[r] ?? 0}
                </Kv>
              ))}
            </dl>
            <p className="muted">{t("admin.q.queueFullNote")}</p>
            <DayTable caption={t("admin.q.failsafeByDay")} rows={data.failsafe_handoffs.by_day} keys={REASONS} label={(k) => t(`admin.reason.${k}` as MessageKey)} />
          </Section>

          <Section id="q-snapshot" title={t("admin.q.fromSnapshot")}>
            <SnapshotNotice snap={snap} testId="q-snapshot-notice" />
            {snap.constrained_replies && (
              <dl className="kv">
                <Kv label={t("admin.q.constrained")} testId="q-constrained">
                  {snap.constrained_replies.constrained} / {snap.constrained_replies.patient_messages}
                  {snap.constrained_replies.share !== null && <> (<bdi>{(snap.constrained_replies.share * 100).toFixed(1)}%</bdi>)</>}
                </Kv>
              </dl>
            )}
            {snap.inbound_checked_by_day && (
              <DayTable caption={t("admin.q.inboundChecked")} rows={snap.inbound_checked_by_day} keys={inboundLabels} label={(k) => tOr(`admin.source.${k}`, tOr(`code.${k}`, words(k)))} />
            )}
            {snap.escalations_raised_by_day && (
              <DayTable
                caption={t("admin.q.raisedFromAudit")}
                rows={snap.escalations_raised_by_day}
                keys={[...new Set(snap.escalations_raised_by_day.flatMap((r) => Object.keys(r).filter((k) => k !== "day")))].sort()}
                label={(k) => tOr(`admin.source.${k}`, tOr(`code.${k}`, words(k)))}
              />
            )}
          </Section>

          <Section id="q-templates" title={t("admin.q.templates")}>
            <dl className="kv">
              {Object.entries(data.templates.states).map(([k, v]) => (
                <Kv key={k} label={t("admin.q.templateState")}>
                  <AdminCode group="code" code={k} />: {v}
                </Kv>
              ))}
              <Kv label={t("admin.q.effective")} testId="q-effective">{data.templates.effective}</Kv>
            </dl>
            <h3>{t("admin.q.recentApprovals")}</h3>
            {data.templates.recent_approvals.length === 0 ? (
              <p className="muted">{t("admin.none")}</p>
            ) : (
              <RecordList
                caption={t("admin.q.recentApprovals")}
                rows={data.templates.recent_approvals}
                rowKey={(r) => `${r.key}@${r.version}`}
                columns={[
                  tplColumn(t("admin.col.template")),
                  { key: "at", line: "end", header: t("admin.col.when"), render: (r) => (r.approved_at ? <When at={r.approved_at} /> : "—") },
                  { key: "basis", line: 2, header: t("admin.col.basis"), render: (r) => (r.approval_basis ? <>{t("admin.col.basis")}: <AdminCode group="code" code={r.approval_basis} /></> : null) },
                  { key: "guard", line: 2, header: t("admin.col.guardModel"), render: (r) => (r.guard_model_id ? <>{t("admin.col.guardModel")}: <code dir="ltr">{r.guard_model_id}</code></> : null) },
                ]}
              />
            )}
            <h3>{t("admin.q.overrides")}</h3>
            {data.templates.overrides.length === 0 ? (
              <p className="muted">{t("admin.none")}</p>
            ) : (
              <RecordList
                caption={t("admin.q.overrides")}
                rows={data.templates.overrides}
                rowKey={(r) => `${r.key}@${r.version}@${r.at}`}
                columns={[
                  tplColumn(t("admin.col.template")),
                  { key: "who", line: 2, header: t("admin.col.approver"), render: (r) => <>{t("admin.col.approver")}: <span dir="ltr">{r.approver} ({r.approver_role})</span></> },
                  { key: "at", line: "end", header: t("admin.col.when"), render: (r) => <When at={r.at} /> },
                  { key: "why", line: 2, header: t("admin.col.justification"), render: (r) => <>{t("admin.col.justification")}: <span dir="auto">{r.justification}</span></> },
                  { key: "ind", line: 2, header: t("admin.col.independence"), render: (r) => (r.independence ? <>{t("admin.col.independence")}: <span dir="auto">{r.independence}</span></> : null) },
                  { key: "eff", line: 2, header: t("admin.col.effective"), render: (r) => `${t("admin.col.effective")}: ${t(r.effective ? "admin.yes" : "admin.no")}` },
                ]}
              />
            )}
            <h3>{t("admin.q.withdrawals")}</h3>
            {data.templates.withdrawals.length === 0 ? (
              <p className="muted">{t("admin.none")}</p>
            ) : (
              <RecordList
                caption={t("admin.q.withdrawals")}
                rows={data.templates.withdrawals}
                rowKey={(r) => `${r.key}@${r.version}@${r.at}`}
                columns={[
                  tplColumn(t("admin.col.template")),
                  { key: "who", line: 2, header: t("admin.col.by"), render: (r) => <>{t("admin.col.by")}: <span dir="ltr">{r.by} ({r.by_role})</span></> },
                  { key: "at", line: "end", header: t("admin.col.when"), render: (r) => <When at={r.at} /> },
                  { key: "why", line: 2, header: t("admin.col.reason"), render: (r) => <>{t("admin.col.reason")}: <span dir="auto">{r.reason}</span></> },
                ]}
              />
            )}
          </Section>

          <Section id="q-eval" title={t("admin.q.eval")}>
            {data.eval.state === "ok" && data.eval.measurements ? (
              <>
                <dl className="kv">
                  <Kv label={t("admin.q.evalReport")}>
                    <code dir="ltr">{data.eval.report}</code>
                  </Kv>
                  <Kv label={t("admin.q.evalSplit")}>
                    <code dir="ltr">{data.eval.split ?? "—"}</code>
                  </Kv>
                </dl>
                <p className="muted">{t("admin.q.cleanFirst")}</p>
                <EvalTable rows={data.eval.measurements} />
              </>
            ) : (
              <p data-testid="q-eval-missing">{t(data.eval.state === "invalid" ? "admin.q.evalInvalid" : "admin.q.evalMissing")}</p>
            )}
          </Section>
        </>
      )}
    </AdminPage>
  );
}
