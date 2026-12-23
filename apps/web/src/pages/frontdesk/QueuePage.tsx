import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";
import { getQueue } from "../../api/frontdesk";
import type { QueueItem } from "../../api/types";
import { fmtDateTime } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { Button } from "../../components/Button";
import { Table } from "../../components/Table";
import { EscalationBanner } from "./EscalationBanner";
import { ErrorText, TriageBadge, UrgencyBadge, staffErrorKey, useStaffToken } from "./shared";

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
        <Button variant="secondary" loading={busy} onClick={() => void load()}>
          {t("fd.refresh")}
        </Button>
      </div>
      <p className="muted">{t("page.frontdesk.queue.body")}</p>
      <p className="note">{t("fd.queue.chatNote")}</p>
      <ErrorText k={error} />
      {/* H17-C2: every open escalation without a recorded action keeps a red-flag banner here */}
      {items
        ?.filter((i) => i.kind === "escalation" && i.acknowledged === false)
        .map((i) => (
          <EscalationBanner
            key={i.id}
            escalationId={i.id}
            reasons={i.reason_codes}
            patient={i.patient_name}
            raisedAt={i.created_at}
            conversationId={i.conversation_id}
            onDone={() => void load()}
          />
        ))}
      {items === null ? (
        <p className="muted" role="status">
          {t("common.loading")}
        </p>
      ) : items.length === 0 ? (
        <p className="empty-state">{t("fd.queue.empty")}</p>
      ) : (
        <Table
          caption={t("page.frontdesk.queue.title")}
          rows={items}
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
                  {tOr(`fd.kind.${i.kind}`, i.kind)}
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
