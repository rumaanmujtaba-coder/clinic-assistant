import { useCallback, useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router";
import { getCallbacks, setCallbackOutcome } from "../../api/frontdesk";
import type { CallbackItem, CallbackStatus } from "../../api/types";
import { fmtDateTime, todayLocal } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { Button } from "../../components/Button";
import { Icon } from "../../components/Icon";
import { Loading } from "../../components/Loading";
import { MoreMenu } from "../../components/MoreMenu";
import { RecordList } from "../../components/RecordList";
import { Facts, SlideOver } from "../../components/SlideOver";
import { Segmented } from "../../components/Segmented";
import { StatRow } from "../../components/StatRow";
import { SeverityPill, severityTone } from "../../components/StatusBadge";
import { Group, groupBy, useList } from "../../components/useList";
import { Waiting, oldest, useAge } from "../../components/Waiting";
import { When } from "../../components/When";
import { ErrorText, staffErrorKey, useStaffToken } from "./shared";

const OUTCOMES: Exclude<CallbackStatus, "open">[] = ["called_back", "no_answer", "done"];

const URGENCIES = ["emergency", "urgent", "review", "info"] as const;
const STATUS_ICON: Record<CallbackStatus, string> = { open: "◔", called_back: "✓", no_answer: "○", done: "✓" };

// Callback queue (ADR 0030 §5): keypad "call me back" requests and calls staff could not take.
// The server's order (emergencies first, then oldest first), under one heading per urgency. Minimal data: the
// phone to ring, time, reason, language and a link to the transcript; no name, no clinical text.
// Each outcome is recorded append-only and audited on the server.
export function CallbacksPage() {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const [items, setItems] = useState<CallbackItem[] | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [showDone, setShowDone] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const [view, setView] = useState<"grouped" | "list">("grouped");
  const age = useAge();

  const load = useCallback(async () => {
    try {
      setItems(await getCallbacks(token, showDone));
      setError(null);
    } catch (err) {
      setError(staffErrorKey(err));
    }
  }, [token, showDone]);

  useEffect(() => {
    void load();
    const h = window.setInterval(() => void load(), 10_000);
    return () => window.clearInterval(h);
  }, [load]);

  async function record(item: CallbackItem, outcome: Exclude<CallbackStatus, "open">) {
    setBusy(`${item.id}:${outcome}`);
    setSaved(false);
    try {
      await setCallbackOutcome(token, item.id, outcome);
      setSaved(true);
      await load();
    } catch (err) {
      setError(staffErrorKey(err));
    } finally {
      setBusy(null);
    }
  }

  const open = items?.find((i) => i.id === openId) ?? null;
  const reason = (i: CallbackItem) => t(`fd.cb.reason.${i.reason}` as MessageKey);
  const language = (l: string | null) => (l ? t(`fd.cb.lang.${l}` as MessageKey) : t("fd.none"));
  const phone = (i: CallbackItem) => (i.phone ? <bdi dir="ltr" className="nowrap">{i.phone}</bdi> : <span className="muted">{t("fd.cb.noPhone")}</span>);
  const status = (i: CallbackItem) => (
    <span className="badge">
      <span className="badge__icon" aria-hidden="true">{STATUS_ICON[i.status]}</span>
      <span className="badge__text" data-testid="cb-status">{t(`fd.cb.status.${i.status}` as MessageKey)}</span>
    </span>
  );
  const transcript = (i: CallbackItem) =>
    i.conversation_id ? <Link to={`/staff/frontdesk/conversations?c=${encodeURIComponent(i.conversation_id)}`}>{t("fd.cb.open")}</Link> : <span className="muted">{t("fd.none")}</span>;
  const patient = (i: CallbackItem) =>
    i.patient_id ? (
      <Link to={`/staff/frontdesk/patients?id=${encodeURIComponent(i.patient_id)}`}>{t("fd.lookup.open")}</Link>
    ) : i.phone ? (
      <Link to={`/staff/frontdesk/patients?q=${encodeURIComponent(i.phone)}`}>{t("fd.lookup.find")}</Link>
    ) : (
      <span className="muted">{t("fd.none")}</span>
    );
  const isOpen = (i: CallbackItem) => i.status === "open";
  // There is no due time in the data: "overdue" = still waiting from an earlier day.
  const overdue = (i: CallbackItem) => isOpen(i) && todayLocal(new Date(i.created_at)) < todayLocal();
  const urgent = (i: CallbackItem) => isOpen(i) && i.urgency === "emergency";
  const longest = oldest((items ?? []).filter(isOpen), (i) => i.created_at);
  const count = (f: (i: CallbackItem) => boolean) => (items ?? []).filter(f).length;
  const { shown, toolbar, nothing, pick } = useList(items, {
    quick: { emergency: urgent, open: isOpen, overdue, longest: (i) => i.id === longest?.id },
    text: (i) => `${i.phone ?? ""} ${reason(i)}`,
    searchLabel: t("fd.cb.search"),
    filters: [
      { key: "urgency", label: t("fd.col.urgency"), get: (i) => i.urgency, name: (v) => t(`urgency.${v}` as MessageKey) },
      { key: "status", label: t("fd.cb.status"), get: (i) => i.status, name: (v) => t(`fd.cb.status.${v}` as MessageKey) },
      { key: "language", label: t("fd.cb.language"), get: (i) => i.language, name: language },
      { key: "reason", label: t("fd.col.reason"), get: (i) => i.reason, name: (v) => t(`fd.cb.reason.${v}` as MessageKey) },
    ],
    // Within each urgency group; the groups themselves always run from emergency down.
    sorts: [
      { key: "oldest", label: t("sort.oldest") },
      { key: "newest", label: t("sort.newest"), cmp: (a, b) => b.created_at.localeCompare(a.created_at) },
    ],
  });

  return (
    <div className="stack fd-page">
      <div className="row page-head">
        <h1>{t("page.frontdesk.callbacks.title")}</h1>
        <Button variant="secondary" icon={<Icon name="refresh" />} onClick={() => void load()}>
          {t("fd.refresh")}
        </Button>
      </div>
      <p className="muted">{t("page.frontdesk.callbacks.body")}</p>
      <label className="switch-row">
        <input type="checkbox" className="switch" checked={showDone} onChange={(e) => setShowDone(e.target.checked)} data-testid="cb-show-done" />
        {t("fd.cb.showDone")}
      </label>
      <ErrorText k={error} />
      {saved && <p className="saved-note" role="status">{t("fd.cb.saved")}</p>}
      {items && (
        <StatRow
          label={t("stats.label")}
          items={[
            { key: "emergency", icon: "flag", label: t("stats.emergencies"), n: count(urgent), flag: count(urgent) > 0, ...pick("emergency") },
            { key: "open", icon: "callback", label: t("fd.cb.status.open"), n: count(isOpen), ...pick("open") },
            { key: "overdue", icon: "hourglass", label: t("stats.overdue"), sub: t("stats.overdue.sub"), n: count(overdue), ...pick("overdue") },
            { key: "longest", icon: "clock", label: t("stats.longest"), n: (longest && age(longest.created_at)) ?? 0, ...pick("longest") },
          ]}
        />
      )}
      {items && items.length > 0 && (
        <Segmented label={t("view.label")} value={view} onChange={setView} options={[{ value: "grouped", label: t("view.byUrgency") }, { value: "list", label: t("view.list") }]} />
      )}
      {toolbar}
      {open && (
        <SlideOver key={open.id} title={phone(open)} onClose={() => setOpenId(null)} testId="cb-detail">
          <Facts
            rows={[
              [t("fd.col.urgency"), <SeverityPill level={open.urgency} />],
              [t("fd.col.reason"), reason(open)],
              [t("fd.cb.status"), status(open)],
              [t("fd.col.time"), <bdi>{fmtDateTime(open.created_at, lang)}</bdi>],
              ...(open.status_at ? ([[t("fd.cb.recordedAt"), <bdi>{fmtDateTime(open.status_at, lang)}</bdi>]] as [string, ReactNode][]) : []),
              [t("fd.cb.language"), language(open.language)],
              [t("fd.cb.transcript"), transcript(open)],
              [t("fd.col.patient"), patient(open)],
            ]}
          />
          <div className="row">
            {OUTCOMES.map((o) => (
              <Button key={o} variant={o === "called_back" ? "primary" : "secondary"} loading={busy === `${open.id}:${o}`} disabled={busy !== null} onClick={() => void record(open, o)}>
                {t(`fd.cb.mark.${o}` as MessageKey)}
              </Button>
            ))}
          </div>
        </SlideOver>
      )}
      {items === null ? (
        !error && <Loading />
      ) : items.length === 0 ? (
        <p className="empty-state">{t("fd.cb.empty")}</p>
      ) : shown.length === 0 ? (
        nothing
      ) : (
        (view === "list" ? [["all", shown] as [string, CallbackItem[]]] : groupBy(shown, (i) => i.urgency, URGENCIES)).map(([u, list]) => (
          <Group key={u} title={u === "all" ? t("view.all") : t(`urgency.${u}` as MessageKey)} n={list.length}>
            <RecordList
              caption={`${t("page.frontdesk.callbacks.title")}: ${u === "all" ? t("view.all") : t(`urgency.${u}` as MessageKey)}`}
              tone={(i) => severityTone(i.urgency)}
              rows={list}
              rowKey={(i) => i.id}
              onOpen={(i) => setOpenId(i.id)}
              selected={openId}
              columns={[
                { key: "reason", line: 1, header: t("fd.col.reason"), render: reason },
                { key: "urgency", line: 1, header: t("fd.col.urgency"), render: (i) => <SeverityPill level={i.urgency} /> },
                { key: "phone", line: 2, header: t("fd.cb.phone"), render: (i) => <strong>{phone(i)}</strong> },
                { key: "time", line: 2, header: t("fd.col.time"), render: (i) => <When at={i.created_at} /> },
                { key: "age", line: 2, header: t("age.label"), render: (i) => (isOpen(i) ? <Waiting since={i.created_at} /> : null) },
                { key: "status", line: 2, header: t("fd.cb.status"), render: status },
                { key: "language", line: 2, header: t("fd.cb.language"), render: (i) => (i.language ? language(i.language) : null) },
                { key: "transcript", line: 2, header: t("fd.cb.transcript"), render: (i) => (i.conversation_id ? transcript(i) : null) },
                { key: "patient", line: 2, header: t("fd.col.patient"), render: (i) => (i.patient_id || i.phone ? patient(i) : null) },
                {
                  key: "actions",
                  line: "end",
                  header: t("fd.cb.actions"),
                  render: (i) => (
                    <>
                      <Button className="btn--sm" loading={busy === `${i.id}:called_back`} disabled={busy !== null} onClick={() => void record(i, "called_back")}>
                        {t("fd.cb.mark.called_back")}
                      </Button>
                      <MoreMenu
                        name={i.phone ?? reason(i)}
                        items={(["no_answer", "done"] as const).map((o) => ({ key: o, label: t(`fd.cb.mark.${o}`), disabled: busy !== null, onSelect: () => void record(i, o) }))}
                      />
                    </>
                  ),
                },
              ]}
            />
          </Group>
        ))
      )}
    </div>
  );
}
