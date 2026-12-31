import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";
import { getQueue } from "../../api/frontdesk";
import type { QueueItem } from "../../api/types";
import { fmtDateTime } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { Button } from "../../components/Button";
import { Icon } from "../../components/Icon";
import { Loading } from "../../components/Loading";
import { Table } from "../../components/Table";
import { EscalationBanner } from "./EscalationBanner";
import { groupEscalations, isRedFlag } from "./escalationGroups";
import { ErrorText, TriageBadge, UrgencyBadge, staffErrorKey, useStaffToken } from "./shared";

const grouped = (items: QueueItem[]) =>
  groupEscalations(items.map((i) => ({ id: i.id, severity: i.urgency, reason_codes: i.reason_codes, patient: i.patient_name, raised_at: i.created_at, conversation_id: i.conversation_id ?? null })));

/** L-2: one table row per conversation's escalations (the first, most severe row of the server's
 * order, with every reason); every other item is kept as it is. */
function queueRows(items: QueueItem[]): QueueItem[] {
  const esc = items.filter((i) => i.kind === "escalation");
  const rows = grouped(esc).map((g) => ({ ...esc.find((i) => i.id === g.ids[0])!, urgency: g.severity, reason_codes: [...g.reasons, ...g.reviewReasons], patient_name: g.patient }));
  return [...rows, ...items.filter((i) => i.kind !== "escalation")];
}

// Live queue (GET /frontdesk/queue). Shown EXACTLY in the server's order: escalations first by
// severity, then the triage level (confirmed, else proposed; ADR 0037) / urgency, then oldest (H17-C3 is enforced server-side; the table is not
// re-sortable so the pinned order cannot be lost).
export function QueuePage() {
  const { t, tOr, lang } = useI18n();
  const token = useStaffToken();
  const [items, setItems] = useState<QueueItem[] | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setBusy(true);
    try {
      setItems(await getQueue(token));
      setError(null);
    } catch (err) {
      setError(staffErrorKey(err));
    } finally {
      setBusy(false);
    }
  }, [token]);

  useEffect(() => {
    void load();
    // ADR 0030 §5: a caller asking for staff must show up straight away.
    const id = window.setInterval(() => void load(), 5_000);
    return () => window.clearInterval(id);
  }, [load]);

  return (
    <div className="stack fd-page">
      <div className="row page-head">
        <h1>{t("page.frontdesk.queue.title")}</h1>
        <Button variant="secondary" icon={<Icon name="refresh" />} loading={busy} onClick={() => void load()}>
          {t("fd.refresh")}
        </Button>
      </div>
      <p className="muted">{t("page.frontdesk.queue.body")}</p>
      <p className="note">{t("fd.queue.chatNote")}</p>
      <ErrorText k={error} />
      {/* H17-C2: every open escalation without a recorded action keeps a red-flag banner here */}
      {grouped((items ?? []).filter((i) => i.kind === "escalation" && i.acknowledged === false)).map((g) => (
        <EscalationBanner key={g.key} group={g} onDone={() => void load()} />
      ))}
      {items === null ? (
        <Loading />
      ) : items.length === 0 ? (
        <p className="empty-state">{t("fd.queue.empty")}</p>
      ) : (
        <Table
          caption={t("page.frontdesk.queue.title")}
          rows={queueRows(items)}
          rowKey={(i) => i.id}
          columns={[
            {
              key: "urgency",
              header: t("fd.col.urgency"),
              render: (i) => (
                <span className="stack-tight">
                  <UrgencyBadge level={i.urgency} />
                  {i.triage_level && <TriageBadge level={i.triage_level} confirmed={Boolean(i.triage_confirmed)} />}
                </span>
              ),
            },
            {
              key: "kind",
              header: t("fd.col.kind"),
              render: (i) => (
                <span>
                  {i.kind === "escalation" ? t(isRedFlag(i.urgency) ? "redflag.label" : "fd.review.label") : tOr(`fd.kind.${i.kind}`, i.kind)}
                  {i.waiting_staff && (
                    <>
                      {" · "}
                      <strong data-testid="queue-waiting">{t("fd.waitingStaff")}</strong>
                    </>
                  )}
                  {i.kind !== "escalation" && i.conversation_id && (
                    <>
                      {" · "}
                      <Link to={`/staff/frontdesk/conversations?c=${encodeURIComponent(i.conversation_id)}`}>{t(i.channel === "voice" ? "fd.openCall" : "fd.openChat")}</Link>
                    </>
                  )}
                </span>
              ),
            },
            {
              key: "reason",
              header: t("fd.col.reason"),
              render: (i) => (
                <span className="codes">
                  {i.reason_codes.map((c) => (
                    <code key={c} dir="ltr">
                      {c}
                    </code>
                  ))}
                </span>
              ),
            },
            {
              key: "patient",
              header: t("fd.col.patient"),
              render: (i) =>
                i.patient_name ? (
                  i.patient_id ? (
                    <Link to={`/staff/frontdesk/patients?id=${encodeURIComponent(i.patient_id)}`}>
                      <span dir="auto">{i.patient_name}</span>
                    </Link>
                  ) : (
                    <span dir="auto">{i.patient_name}</span>
                  )
                ) : (
                  <span className="muted">{t("fd.none")}</span>
                ),
            },
            { key: "time", header: t("fd.col.time"), render: (i) => <bdi>{fmtDateTime(i.created_at, lang)}</bdi> },
          ]}
        />
      )}
    </div>
  );
}
