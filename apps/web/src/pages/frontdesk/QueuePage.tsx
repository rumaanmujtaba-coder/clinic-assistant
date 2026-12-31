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
import { MoreMenu } from "../../components/MoreMenu";
import { StatRow } from "../../components/StatRow";
import { SeverityPill, severityTone } from "../../components/StatusBadge";
import { Group, byAge, useList } from "../../components/useList";
import { Waiting, oldest, useAge } from "../../components/Waiting";
import { When } from "../../components/When";
import { reasonText } from "../../reasons";
import { EscalationBanner } from "./EscalationBanner";
import { groupEscalations, isRedFlag } from "./escalationGroups";
import { recordAlertAction } from "./recordAlertAction";
import { ErrorText, TriageBadge, staffErrorKey, useStaffToken } from "./shared";

const grouped = (items: QueueItem[]) =>
  groupEscalations(items.map((i) => ({ id: i.id, severity: i.urgency, reason_codes: i.reason_codes, patient: i.patient_name, raised_at: i.created_at, conversation_id: i.conversation_id ?? null })));

type Item = QueueItem & { ids: string[]; reviewReasons: string[] };

/** L-2: one row per conversation's escalations (the first, most severe row of the server's order,
 * with every reason); every other item is kept as it is. */
function queueRows(items: QueueItem[]): Item[] {
  const esc = items.filter((i) => i.kind === "escalation");
  const rows = grouped(esc).map((g) => ({ ...esc.find((i) => i.id === g.ids[0])!, ids: g.ids, urgency: g.severity, reason_codes: g.reasons, reviewReasons: g.reviewReasons, patient_name: g.patient }));
  return [...rows, ...items.filter((i) => i.kind !== "escalation").map((i) => ({ ...i, ids: [i.id], reviewReasons: [] }))];
}
const isEsc = (i: QueueItem) => i.kind === "escalation";
const isFlag = (i: QueueItem) => isEsc(i) && isRedFlag(i.urgency);

// Live queue (GET /frontdesk/queue). Shown EXACTLY in the server's order: escalations first by
// severity, then the triage level (confirmed, else proposed; ADR 0037) / urgency, then oldest (H17-C3 is enforced server-side; the table is not
// re-sortable so the pinned order cannot be lost). UI refresh 4 (owner request 2026-12-31): the list
// is shown as "New today" and "Older", each in that order; the banners stay above both, both are
// always open, and "Older" says how many red flags it holds.
export function QueuePage() {
  const { t, tOr, lang } = useI18n();
  const token = useStaffToken();
  const [items, setItems] = useState<QueueItem[] | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [busy, setBusy] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const [saved, setSaved] = useState(0);
  const age = useAge();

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
  const triage = (i: QueueItem) => (i.triage_level ? <TriageBadge level={i.triage_level} confirmed={Boolean(i.triage_confirmed)} /> : null);
  const reasons = (i: Item) => (i.reason_codes.length ? <Reasons codes={i.reason_codes} also={i.reviewReasons} /> : null);
  // An escalation is named by its reason; anything else by what it is, with the reason under it.
  const title = (i: Item) => (isEsc(i) ? (reasons(i) ?? t(isFlag(i) ? "fd.redflag.noReason" : "fd.review.noReason")) : kind(i));

  /** The same audited actions as on the banner, for an escalation whose banner is gone. */
  async function act(i: Item, action: "take_over" | "call_patient") {
    setBusy(true);
    try {
      await recordAlertAction(token, i.ids, i.conversation_id ?? null, action);
      setSaved((n) => n + 1);
      await load();
    } catch (err) {
      setError(staffErrorKey(err));
    } finally {
      setBusy(false);
    }
  }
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
      <Link className="btn btn--secondary btn--sm" to={`/staff/frontdesk/conversations?c=${encodeURIComponent(i.conversation_id)}`}>{t(i.channel === "voice" ? "fd.openCall" : "fd.openChat")}</Link>
    ) : null;
  // No sorting here: the server's order keeps escalations on top (H17-C3). Filters only narrow the
  // list; the banners above it are never filtered.
  const longest = oldest(rows ?? [], (i) => i.created_at);
  const { shown, toolbar, nothing, pick } = useList(rows, {
    quick: {
      flags: isFlag,
      staff: (i) => Boolean(i.waiting_staff),
      review: (i) => i.urgency === "review",
      longest: (i) => i.id === longest?.id,
      chat: (i) => i.channel === "chat",
      call: (i) => i.channel === "voice",
    },
    text: (i) => `${i.patient_name ?? ""} ${kind(i)} ${[...i.reason_codes, ...i.reviewReasons].map((c) => reasonText(c, t)).join(" ")}`,
    searchLabel: t("fd.queue.search"),
    filters: [
      { key: "urgency", label: t("fd.col.urgency"), get: (i) => i.urgency, name: (v) => t(`urgency.${v}` as MessageKey) },
      { key: "kind", label: t("fd.col.kind"), get: kind, name: (v) => v },
    ],
  });

  const pending = grouped((items ?? []).filter((i) => i.kind === "escalation" && i.acknowledged === false));
  const count = (f: (i: Item) => boolean) => (rows ?? []).filter(f).length;

  return (
    <div className="stack fd-page">
      <div className="row page-head">
        <h1>{t("page.frontdesk.queue.title")}</h1>
        <Button variant="secondary" icon={<Icon name="refresh" />} loading={busy} onClick={() => void load()}>
          {t("fd.refresh")}
        </Button>
      </div>
      <p className="muted">{t("page.frontdesk.queue.body")}</p>
      <ErrorText k={error} />
      {saved > 0 && <p key={saved} className="saved-note" role="status">{t("home.flags.recorded")}</p>}
      {rows && (
        <StatRow
          label={t("stats.label")}
          items={[
            { key: "flags", icon: "flag", label: t("home.desk.redFlags"), n: count(isFlag), flag: count(isFlag) > 0, ...pick("flags") },
            { key: "staff", icon: "hourglass", label: t("fd.waitingStaff"), n: count((i) => Boolean(i.waiting_staff)), ...pick("staff") },
            { key: "review", icon: "review", label: t("fd.review.label"), n: count((i) => i.urgency === "review"), ...pick("review") },
            { key: "longest", icon: "clock", label: t("stats.longest"), n: (longest && age(longest.created_at)) ?? 0, ...pick("longest") },
            { key: "chat", icon: "chats", label: t("stats.chats"), n: count((i) => i.channel === "chat"), ...pick("chat") },
            { key: "call", icon: "phone", label: t("stats.calls"), n: count((i) => i.channel === "voice"), ...pick("call") },
          ]}
        />
      )}
      {/* H17-C2: every open escalation without a recorded action keeps a red-flag banner here */}
      {pending.length > 0 && (
        <div className="flag-stack">
          {pending.map((g) => (
            <EscalationBanner key={g.key} group={g} onDone={() => void load()} />
          ))}
        </div>
      )}
      {toolbar}
      {open && (
        <SlideOver key={open.id} title={title(open)} onClose={() => setOpenId(null)} testId="queue-detail">
          <Facts
            rows={[
              [t("fd.col.urgency"), <span className="pills"><SeverityPill level={open.urgency} escalation={isEsc(open)} />{triage(open)}</span>],
              [t("fd.col.kind"), kind(open)],
              [t("fd.col.reason"), reasons(open) ?? t("fd.none")],
              [t("fd.col.patient"), patient(open) ?? t("fd.redflag.unverified")],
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
        byAge(shown, (i) => i.created_at).map(([part, list]) => {
          const name = t(part === "new" ? "group.newToday" : "group.older");
          return (
            <Group key={part} title={name} n={list.length} flags={list.filter(isFlag).length}>
              <RecordList
                caption={`${t("page.frontdesk.queue.title")}: ${name}`}
                rows={list}
                rowKey={(i) => i.id}
                onOpen={(i) => setOpenId(i.id)}
                selected={openId}
                tone={(i) => severityTone(i.urgency, isEsc(i))}
                columns={[
                  { key: "title", line: 1, header: t("fd.col.reason"), render: title },
                  { key: "urgency", line: 1, header: t("fd.col.urgency"), render: (i) => <SeverityPill level={i.urgency} escalation={isEsc(i)} /> },
                  { key: "patient", line: 2, header: t("fd.col.patient"), render: (i) => patient(i) ?? t("fd.redflag.unverified") },
                  { key: "channel", line: 2, header: t("esc.col.channel"), render: (i) => (i.channel ? t(i.channel === "voice" ? "esc.channel.voice" : "esc.channel.chat") : null) },
                  { key: "time", line: 2, header: t("fd.col.time"), render: (i) => <When at={i.created_at} /> },
                  { key: "age", line: 2, header: t("age.label"), render: (i) => <Waiting since={i.created_at} /> },
                  { key: "waiting", line: 2, header: t("fd.waitingStaff"), render: (i) => (i.waiting_staff ? <strong data-testid="queue-waiting">{t("fd.waitingStaff")}</strong> : null) },
                  { key: "why", line: 2, header: t("fd.col.kind"), render: (i) => (isEsc(i) ? null : reasons(i)) },
                  { key: "triage", line: 2, header: t("fd.lookup.triage"), render: triage },
                  {
                    key: "chat",
                    line: "end",
                    header: t("fd.col.actions"),
                    render: (i) => (
                      <>
                        {chat(i)}
                        {isEsc(i) && i.conversation_id && (
                          <MoreMenu
                            name={i.patient_name ?? t("fd.redflag.unverified")}
                            items={[
                              { key: "take", label: t("redflag.takeOver"), disabled: busy, onSelect: () => void act(i, "take_over") },
                              { key: "call", label: t("queue.recordCall"), disabled: busy, onSelect: () => void act(i, "call_patient") },
                              { key: "view", label: t("queue.details"), onSelect: () => setOpenId(i.id) },
                            ]}
                          />
                        )}
                      </>
                    ),
                  },
                ]}
              />
            </Group>
          );
        })
      )}
      <p className="muted">{t("fd.queue.chatNote")}</p>
    </div>
  );
}
