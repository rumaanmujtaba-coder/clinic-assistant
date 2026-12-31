import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { getQueue } from "../../api/frontdesk";
import type { QueueItem } from "../../api/types";
import { fmtDateTime } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { Button } from "../../components/Button";
import { Icon } from "../../components/Icon";
import { Loading } from "../../components/Loading";
import { Reasons } from "../../components/Reasons";
import { RecordList } from "../../components/RecordList";
import { Facts, SlideOver } from "../../components/SlideOver";
import { useList } from "../../components/useList";
import { When } from "../../components/When";
import { reasonText } from "../../reasons";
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
  const [openId, setOpenId] = useState<string | null>(null);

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

  const rows = useMemo(() => (items === null ? null : queueRows(items)), [items]);
  const open = rows?.find((i) => i.id === openId) ?? null;
  const kind = (i: QueueItem) => (i.kind === "escalation" ? t(isRedFlag(i.urgency) ? "redflag.label" : "fd.review.label") : tOr(`fd.kind.${i.kind}`, i.kind));
  const urgency = (i: QueueItem) => (
    <span className="pills">
      <UrgencyBadge level={i.urgency} />
      {i.triage_level && <TriageBadge level={i.triage_level} confirmed={Boolean(i.triage_confirmed)} />}
    </span>
  );
  const patient = (i: QueueItem) =>
    i.patient_name && i.patient_id ? (
      <Link to={`/staff/frontdesk/patients?id=${encodeURIComponent(i.patient_id)}`}>
        <span dir="auto">{i.patient_name}</span>
      </Link>
    ) : i.patient_name ? (
      <span dir="auto">{i.patient_name}</span>
    ) : null;
  const chat = (i: QueueItem) =>
    i.conversation_id ? (
      <Link className="btn btn--secondary" to={`/staff/frontdesk/conversations?c=${encodeURIComponent(i.conversation_id)}`}>{t(i.channel === "voice" ? "fd.openCall" : "fd.openChat")}</Link>
    ) : null;
  // No sorting here: the server's order keeps escalations on top (H17-C3). Filters only narrow the
  // list; the banners above it are never filtered.
  const { shown, toolbar, nothing } = useList(rows, {
    text: (i) => `${i.patient_name ?? ""} ${kind(i)} ${i.reason_codes.map((c) => reasonText(c, t)).join(" ")}`,
    searchLabel: t("fd.queue.search"),
    filters: [
      { key: "urgency", label: t("fd.col.urgency"), get: (i) => i.urgency, name: (v) => t(`urgency.${v}` as MessageKey) },
      { key: "kind", label: t("fd.col.kind"), get: kind, name: (v) => v },
    ],
  });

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
      {toolbar}
      {open && (
        <SlideOver key={open.id} title={open.patient_name ? <span dir="auto">{open.patient_name}</span> : kind(open)} onClose={() => setOpenId(null)} testId="queue-detail">
          <Facts
            rows={[
              [t("fd.col.urgency"), urgency(open)],
              [t("fd.col.kind"), kind(open)],
              [t("fd.col.reason"), open.reason_codes.length ? <Reasons codes={open.reason_codes} /> : t("fd.none")],
              [t("fd.col.patient"), patient(open) ?? t("fd.none")],
              [t("fd.col.time"), <bdi>{fmtDateTime(open.created_at, lang)}</bdi>],
              ...(open.actions?.length ? ([[t("fd.queue.recorded"), open.actions.map((a) => tOr(`fd.queue.action.${a}`, a)).join(lang === "ur" ? "، " : ", ")]] as [string, ReactNode][]) : []),
            ]}
          />
          <div className="row">{chat(open)}</div>
        </SlideOver>
      )}
      {items === null ? (
        !error && <Loading />
      ) : items.length === 0 ? (
        <p className="empty-state">{t("fd.queue.empty")}</p>
      ) : shown.length === 0 ? (
        nothing
      ) : (
        <RecordList
          caption={t("page.frontdesk.queue.title")}
          rows={shown}
          rowKey={(i) => i.id}
          onOpen={(i) => setOpenId(i.id)}
          selected={openId}
          columns={[
            { key: "urgency", line: 1, header: t("fd.col.urgency"), render: urgency },
            { key: "kind", line: 1, header: t("fd.col.kind"), render: kind },
            { key: "waiting", line: 1, header: t("fd.waitingStaff"), render: (i) => (i.waiting_staff ? <strong className="badge badge--accent" data-testid="queue-waiting">{t("fd.waitingStaff")}</strong> : null) },
            { key: "patient", line: 2, header: t("fd.col.patient"), render: patient },
            { key: "reason", line: 2, header: t("fd.col.reason"), render: (i) => (i.reason_codes.length ? <Reasons codes={i.reason_codes} /> : null) },
            { key: "time", line: 2, header: t("fd.col.time"), render: (i) => <When at={i.created_at} /> },
            { key: "chat", line: "end", header: t("fd.col.actions"), render: chat },
          ]}
        />
      )}
    </div>
  );
}
