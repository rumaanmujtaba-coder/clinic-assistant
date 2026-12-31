import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";
import { getCallbacks, setCallbackOutcome } from "../../api/frontdesk";
import type { CallbackItem, CallbackStatus } from "../../api/types";
import { fmtDateTime } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { Button } from "../../components/Button";
import { Icon } from "../../components/Icon";
import { Loading } from "../../components/Loading";
import { Table } from "../../components/Table";
import { ErrorText, UrgencyBadge, staffErrorKey, useStaffToken } from "./shared";

const OUTCOMES: Exclude<CallbackStatus, "open">[] = ["called_back", "no_answer", "done"];

// Callback queue (ADR 0030 §5): keypad "call me back" requests and calls staff could not take.
// Shown EXACTLY in the server's order (emergencies first, then oldest first). Minimal data: the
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
      {items === null ? (
        <Loading />
      ) : items.length === 0 ? (
        <p className="empty-state">{t("fd.cb.empty")}</p>
      ) : (
        <Table
          caption={t("page.frontdesk.callbacks.title")}
          rows={items}
          rowKey={(i) => i.id}
          columns={[
            { key: "urgency", header: t("fd.col.urgency"), render: (i) => <UrgencyBadge level={i.urgency} /> },
            { key: "time", header: t("fd.col.time"), render: (i) => <bdi>{fmtDateTime(i.created_at, lang)}</bdi> },
            { key: "phone", header: t("fd.cb.phone"), render: (i) => (i.phone ? <bdi dir="ltr">{i.phone}</bdi> : <span className="muted">{t("fd.cb.noPhone")}</span>) },
            { key: "reason", header: t("fd.col.reason"), render: (i) => t(`fd.cb.reason.${i.reason}` as MessageKey) },
            { key: "language", header: t("fd.cb.language"), render: (i) => (i.language ? t(`fd.cb.lang.${i.language}` as MessageKey) : t("fd.none")) },
            {
              key: "transcript",
              header: t("fd.cb.transcript"),
              render: (i) => (i.conversation_id ? <Link to={`/staff/frontdesk/conversations?c=${encodeURIComponent(i.conversation_id)}`}>{t("fd.cb.open")}</Link> : <span className="muted">{t("fd.none")}</span>),
            },
            {
              key: "patient",
              header: t("fd.col.patient"),
              render: (i) =>
                i.patient_id ? (
                  <Link to={`/staff/frontdesk/patients?id=${encodeURIComponent(i.patient_id)}`}>{t("fd.lookup.open")}</Link>
                ) : i.phone ? (
                  <Link to={`/staff/frontdesk/patients?q=${encodeURIComponent(i.phone)}`}>{t("fd.lookup.find")}</Link>
                ) : (
                  <span className="muted">{t("fd.none")}</span>
                ),
            },
            { key: "status", header: t("fd.cb.status"), render: (i) => <span data-testid="cb-status">{t(`fd.cb.status.${i.status}` as MessageKey)}</span> },
            {
              key: "actions",
              header: t("fd.cb.actions"),
              render: (i) => (
                <div className="row">
                  {OUTCOMES.map((o) => (
                    <Button key={o} variant="secondary" loading={busy === `${i.id}:${o}`} disabled={busy !== null} onClick={() => void record(i, o)}>
                      {t(`fd.cb.mark.${o}` as MessageKey)}
                    </Button>
                  ))}
                </div>
              ),
            },
          ]}
        />
      )}
    </div>
  );
}
