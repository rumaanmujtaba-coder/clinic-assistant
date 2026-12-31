import { getHealth, type EndpointRow } from "../../api/admin";
import { useI18n } from "../../i18n/I18nProvider";
import { AlertBanner } from "../../components/AlertBanner";
import { StatRow } from "../../components/StatRow";
import { Table } from "../../components/Table";
import { HealthBadge, serviceKind, type HealthKind } from "../../components/HealthBadge";
import { RecordList } from "../../components/RecordList";
import { When } from "../../components/When";
import { AdminCode, AdminPage, Kv, Section, SnapshotNotice, num, useAdminView } from "./shared";

// System health (Phase 13). Our services, the DGX-4 version pins (the backend's last 180 s check;
// this page makes no call to DGX-4), the request limiter, memory against ADR 0002, the audit
// chain (operator snapshot) and the known residual risks. The 4B pair is never probed (rule 15).
// H-1: a check older than 10 min is "stale" (icon + text), never a stale "up".
export const pinKind = (e: EndpointRow): HealthKind =>
  e.stale || e.state === "stale" ? "stale" : e.pin_ok ? "up" : e.reason === "not_checked" || e.state === "unknown" ? "unknown" : "down";

export function HealthPage() {
  const { t } = useI18n();
  const { data, error, busy, load } = useAdminView(getHealth);
  const chain = data?.audit_chain;
  const mem = data?.memory;

  return (
    <AdminPage title="page.admin.health.title" body="page.admin.health.body" busy={busy} onRefresh={() => void load()} error={error} generatedAt={data?.generated_at}>
      {data && chain && mem && (
        <>
          {(data.config_warnings ?? []).map((w) => (
            // A-5: e.g. patients are still told to call the placeholder clinic number
            <div key={w.code} data-testid={`h-config-${w.code}`}>
              <AlertBanner kind="warning" title={t("admin.h.configWarning")}>
                {t(w.code === "clinic_phone_placeholder" ? "admin.h.clinicPhonePlaceholder" : "admin.h.safetyConfigUnreadable", { setting: w.setting })}
              </AlertBanner>
            </div>
          ))}
          <StatRow
            label={t("stats.label")}
            items={[
              { key: "services", icon: "health", label: t("stats.servicesUp"), n: <bdi>{data.services.filter((s) => s.status === "up").length} / {data.services.length}</bdi> },
              { key: "models", icon: "components", label: t("stats.modelsMatch"), n: <bdi>{data.endpoints.filter((e) => pinKind(e) === "up").length} / {data.endpoints.length}</bdi> },
              { key: "memory", icon: "chart", label: t("admin.h.memAvailable"), sub: <HealthBadge kind={mem.status} />, n: mem.host ? t("admin.unit.gib", { n: num(mem.host.mem_available_gib, 0) }) : "—" },
              { key: "chain", icon: "audit", label: t("admin.h.auditChain"), n: <HealthBadge kind={chain.state} />, sub: chain.result ? <HealthBadge kind={chain.result.intact ? "intact" : "broken"} /> : null },
            ]}
          />
          <Section id="h-services" title={t("admin.h.services")}>
            <RecordList
              caption={t("admin.h.services")}
              rows={data.services}
              rowKey={(r) => r.name}
              columns={[
                { key: "name", line: 1, header: t("admin.col.service"), render: (r) => <AdminCode group="svc" code={r.name} /> },
                { key: "status", line: "end", header: t("admin.col.status"), render: (r) => <HealthBadge kind={serviceKind(r.status)} /> },
                { key: "detail", line: 2, header: t("admin.col.detail"), render: (r) => <AdminCode group="code" code={r.detail} /> },
              ]}
            />
            <p className="muted">{t("admin.h.notProbedNote")}</p>
          </Section>

          <Section id="h-models" title={t("admin.h.models")}>
            <p className="muted">{t("admin.h.modelsNote")}</p>
            <RecordList
              caption={t("admin.h.models")}
              rows={data.endpoints}
              rowKey={(r) => r.name}
              columns={[
                { key: "name", line: 1, header: t("admin.col.endpoint"), render: (r) => <AdminCode group="svc" code={r.name} /> },
                { key: "pin", line: "end", header: t("admin.col.pin"), render: (r) => <HealthBadge kind={pinKind(r)} /> },
                { key: "reason", line: 2, header: t("admin.col.detail"), render: (r) => <AdminCode group="code" code={r.reason} /> },
                { key: "model", line: 2, header: t("admin.col.model"), render: (r) => (r.observed_served_id ? <>{t("admin.col.model")}: <code dir="ltr">{r.observed_served_id}</code></> : null) },
                { key: "version", line: 2, header: t("admin.col.version"), render: (r) => (r.observed_version ? <>{t("admin.col.version")}: <code dir="ltr">{r.observed_version}</code></> : null) },
                { key: "checked", line: 2, header: t("admin.col.checked"), render: (r) => <>{t("admin.col.checked")}: {r.checked_at ? <When at={r.checked_at} /> : "—"}</> },
              ]}
            />
          </Section>

          <Section id="h-limiter" title={t("admin.h.limiter")}>
            {data.limiter.length === 0 ? (
              <p className="muted">{t("admin.h.limiterNone")}</p>
            ) : (
              <Table
                caption={t("admin.h.limiter")}
                rows={data.limiter}
                rowKey={(r) => r.endpoint}
                columns={[
                  { key: "ep", header: t("admin.col.endpoint"), render: (r) => <AdminCode group="svc" code={r.endpoint} /> },
                  { key: "inflight", header: t("admin.col.inFlight"), render: (r) => <bdi>{r.in_flight} / {r.max_in_flight}</bdi> },
                  { key: "queued", header: t("admin.col.queued"), render: (r) => <bdi>{r.queued} / {r.max_queue}</bdi> },
                  { key: "peak", header: t("admin.col.peak"), render: (r) => r.peak_in_flight },
                  { key: "full", header: t("admin.col.rejectedFull"), render: (r) => r.rejected_queue_full },
                  { key: "timeout", header: t("admin.col.rejectedTimeout"), render: (r) => r.rejected_queue_timeout },
                ]}
              />
            )}
          </Section>

          <Section id="h-memory" title={t("admin.h.memory")}>
            <dl className="kv">
              <Kv label={t("admin.col.status")} testId="h-memory-status">
                <HealthBadge kind={mem.status} />
              </Kv>
              <Kv label={t("admin.h.memAvailable")}>
                <bdi>{mem.host ? t("admin.unit.gibOf", { n: num(mem.host.mem_available_gib, 1), total: num(mem.host.mem_total_gib, 1) }) : "—"}</bdi>
                {" "}
                <span className="muted">{t("admin.h.alertBelow", { n: num(mem.alert_mem_available_gib, 0) })}</span>
              </Kv>
              <Kv label={t("admin.h.swap")}>
                <bdi>{mem.host ? t("admin.unit.gibOf", { n: num(mem.host.swap_used_gib, 1), total: num(mem.host.swap_total_gib, 1) }) : "—"}</bdi>
              </Kv>
              <Kv label={t("admin.h.swapGrowth")}>
                <bdi>{mem.swap_growth_15min_gib === null ? t("admin.h.swapGrowthNone") : t("admin.unit.gib", { n: num(mem.swap_growth_15min_gib, 2) })}</bdi>
              </Kv>
              <Kv label={t("admin.h.envelope")}>
                <bdi>{t("admin.h.envelopeValue", { envelope: num(mem.envelope_gib, 0), headroom: num(mem.headroom_gib, 0), used: num(mem.resident_footprint_gib, 1) })}</bdi>
              </Kv>
            </dl>
            <Table
              caption={t("admin.h.budgetLines")}
              rows={mem.lines}
              rowKey={(r) => r.line}
              columns={[
                { key: "line", header: t("admin.col.line"), render: (r) => <code dir="ltr" className="nowrap">{r.line}</code> },
                { key: "services", header: t("admin.col.services"), render: (r) => r.services.map((x, i) => <span key={x}>{i > 0 && ", "}<AdminCode group="svc" code={x} /></span>) },
                { key: "cap", header: t("admin.col.cap"), render: (r) => <bdi>{t("admin.unit.gib", { n: num(r.cap_gib, 0) })}</bdi> },
                { key: "resident", header: t("admin.col.resident"), render: (r) => t(r.resident ? "admin.h.resident" : "admin.h.offByDefault") },
                { key: "used", header: t("admin.col.footprint"), render: (r) => <bdi>{r.footprint_gib === null ? "—" : t("admin.unit.gib", { n: num(r.footprint_gib, 2) })}</bdi> },
                { key: "state", header: t("admin.col.status"), render: (r) => <HealthBadge kind={r.footprint_gib === null ? "unknown" : r.over_alert ? "alert" : "ok"} /> },
              ]}
            />
            <p className="muted">{t(mem.footprints_from ? "admin.h.footprintsFromSnapshot" : "admin.h.footprintsNone")}</p>
          </Section>

          <Section id="h-audit" title={t("admin.h.auditChain")}>
            <SnapshotNotice snap={chain} testId="h-audit-snapshot" />
            {chain.result && (
              <dl className="kv">
                <Kv label={t("admin.col.status")} testId="h-audit-result">
                  <HealthBadge kind={chain.result.intact ? "intact" : "broken"} />
                </Kv>
                <Kv label={t("admin.h.rows")}>{chain.result.rows}</Kv>
                <Kv label={t("admin.h.headSeq")}>{chain.result.head_seq ?? "—"}</Kv>
                {chain.result.head_hash && (
                  <Kv label={t("admin.h.headHash")}>
                    <code dir="ltr" className="admin-hash">{chain.result.head_hash}</code>
                  </Kv>
                )}
                {!chain.result.intact && <Kv label={t("admin.h.breaks")}>{chain.result.break_count ?? "—"}</Kv>}
              </dl>
            )}
            <p className="muted">{t("admin.h.auditNote")}</p>
          </Section>

          <Section id="h-risks" title={t("admin.h.risks")}>
            <RecordList
              caption={t("admin.h.risks")}
              rows={data.residual_risks}
              rowKey={(r) => r.id}
              columns={[
                { key: "id", line: 1, header: t("admin.col.id"), render: (r) => <code dir="ltr" className="nowrap">{r.id}</code> },
                { key: "hazard", line: 2, header: t("admin.col.hazard"), render: (r) => <>{t("admin.col.hazard")}: <code dir="ltr" className="nowrap">{r.hazard}</code></> },
                { key: "title", line: 1, header: t("admin.col.risk"), render: (r) => <span dir="ltr">{r.title}</span> },
                { key: "treatment", line: 2, header: t("admin.col.treatment"), render: (r) => <>{t("admin.col.treatment")}: <span dir="ltr">{r.treatment}</span></> },
              ]}
            />
            <p className="muted">{t("admin.h.risksNote")}</p>
          </Section>
        </>
      )}
    </AdminPage>
  );
}
