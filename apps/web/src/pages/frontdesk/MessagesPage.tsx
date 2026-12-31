import { useCallback, useEffect, useState, type FormEvent } from "react";
import { listMessages, sendMessage } from "../../api/frontdesk";
import type { PatientHit, StaffMessage, StaffMessageResult } from "../../api/types";
import { textLang } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { AlertBanner } from "../../components/AlertBanner";
import { Button } from "../../components/Button";
import { Loading } from "../../components/Loading";
import { TextArea } from "../../components/Field";
import { StatusBadge } from "../../components/StatusBadge";
import { CodeTip } from "../../components/Reasons";
import { RecordList } from "../../components/RecordList";
import { StatRow } from "../../components/StatRow";
import { useList } from "../../components/useList";
import { When } from "../../components/When";
import { ErrorText, PatientSearch, staffErrorKey, useStaffToken } from "./shared";

const MAX = 1000;

// Staff-written messages to a patient. Human-authored (never model text) and audited, but still
// an outbound patient message with non-template text (CLAUDE.md rule 1): the server sends it only
// if the deterministic checks (doses, formulary drug names, diagnostic language) AND guard B pass
// (owner decision 2026-12-07, ADR 0022). Clinical content -> "Clinical advice must come from a
// clinician — please phone the patient"; check unavailable -> not sent (fail closed), phone.
export function MessagesPage() {
  const { t } = useI18n();
  const token = useStaffToken();
  const [patient, setPatient] = useState<PatientHit | null>(null);
  const [body, setBody] = useState("");
  const [bodyErr, setBodyErr] = useState<string | undefined>();
  const [result, setResult] = useState<StaffMessageResult | null>(null);
  const [history, setHistory] = useState<StaffMessage[] | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    if (!patient) return;
    try {
      setHistory(await listMessages(token, patient.id));
    } catch (err) {
      setHistory([]);
      setError(staffErrorKey(err));
    }
  }, [token, patient]);

  useEffect(() => {
    setHistory(null);
    setResult(null);
    void load();
  }, [load]);

  async function send(e: FormEvent) {
    e.preventDefault();
    if (!patient) return;
    const text = body.trim();
    if (!text || text.length > MAX) {
      setBodyErr(t("fd.messages.error.body", { max: MAX }));
      return;
    }
    setBodyErr(undefined);
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const r = await sendMessage(token, patient.id, text);
      setResult(r);
      if (r.status === "sent") setBody("");
      await load();
    } catch (err) {
      setError(staffErrorKey(err));
    } finally {
      setBusy(false);
    }
  }

  const notSent = (m: StaffMessage) => {
    const text = t(m.block_kind === "clinical" ? "fd.messages.notSentClinical" : m.block_kind === "unavailable" ? "fd.messages.notSentUnavailable" : "fd.messages.notSentShort");
    return m.reason_code ? <CodeTip text={text} codes={[m.reason_code]} /> : <span>{text}</span>;
  };
  const { shown, toolbar, nothing, pick } = useList(history, {
    quick: { sent: (m) => m.status === "sent", blocked: (m) => m.status === "blocked" },
    text: (m) => `${m.author} ${m.body}`,
    searchLabel: t("fd.messages.search"),
    filters: [{ key: "status", label: t("fd.col.status"), get: (m) => m.status, name: (v) => t(v === "blocked" ? "fd.messages.notSentShort" : "fd.messages.statusSent") }],
    sorts: [
      { key: "newest", label: t("sort.newest"), cmp: (a, b) => b.created_at.localeCompare(a.created_at) },
      { key: "oldest", label: t("sort.oldest"), cmp: (a, b) => a.created_at.localeCompare(b.created_at) },
    ],
  });

  return (
    <div className="stack fd-page">
      <h1>{t("fd.messages.title")}</h1>
      <p className="muted">{t("fd.messages.intro")}</p>
      <PatientSearch selected={patient} onSelect={setPatient} />
      <ErrorText k={error} />

      {patient && (
        <section className="card stack" aria-labelledby="fd-msg-h">
          <h2 id="fd-msg-h">{t("fd.messages.write", { name: patient.name })}</h2>
          {result?.status === "blocked" && (
            <div data-testid="message-blocked" role="alert">
              <AlertBanner kind="warning" title={t("fd.messages.blocked.title")}>
                {t(result.block_kind === "clinical" ? "fd.messages.blocked.clinical" : "fd.messages.blocked.body")}{" "}
                <span>
                  {t("fd.messages.reason")} <code dir="ltr">{result.reason_code ?? t("fd.none")}</code>
                </span>
              </AlertBanner>
            </div>
          )}
          {result?.status === "sent" && (
            <div data-testid="message-sent">
              <AlertBanner kind="info" title={t("fd.messages.sent")} />
            </div>
          )}
          <form className="stack" onSubmit={send} noValidate>
            <TextArea label={t("fd.messages.body")} hint={t("fd.messages.hint", { max: MAX })} value={body} onChange={(e) => setBody(e.target.value)} error={bodyErr} maxLength={MAX} rows={4} />
            <div className="row">
              <Button type="submit" loading={busy}>
                {t("fd.messages.send")}
              </Button>
            </div>
          </form>
        </section>
      )}

      {patient && (
        <section className="stack" aria-labelledby="fd-msg-hist-h">
          <h2 id="fd-msg-hist-h">{t("fd.messages.history")}</h2>
          {history === null ? (
            <Loading />
          ) : history.length === 0 ? (
            <p className="empty-state">{t("fd.messages.none")}</p>
          ) : (
            <>
              <StatRow
                label={t("stats.label")}
                items={[
                  { key: "sent", icon: "send", label: t("fd.messages.statusSent"), n: history.filter((m) => m.status === "sent").length, ...pick("sent") },
                  { key: "blocked", icon: "blocked", label: t("fd.messages.notSentShort"), n: history.filter((m) => m.status === "blocked").length, ...pick("blocked") },
                ]}
              />
              {toolbar}
              {shown.length === 0 ? (
                nothing
              ) : (
                <RecordList
                  caption={t("fd.messages.history")}
                  rows={shown}
                  rowKey={(m) => m.id}
                  columns={[
                    {
                      key: "status",
                      line: 1,
                      header: t("fd.col.status"),
                      render: (m) =>
                        m.status === "blocked" ? (
                          <span className="pills">
                            <StatusBadge kind="blocked" />
                            {notSent(m)}
                          </span>
                        ) : (
                          <span className="badge">
                            <span className="badge__icon" aria-hidden="true">✓</span>
                            <span className="badge__text">{t("fd.messages.statusSent")}</span>
                          </span>
                        ),
                    },
                    {
                      key: "author",
                      line: 1,
                      header: t("fd.col.author"),
                      render: (m) => (
                        <span className="pills">
                          <span dir="auto">{m.author}</span>
                          <span className="badge" data-testid="human-badge">
                            <span className="badge__icon" aria-hidden="true">✍</span>
                            <span className="badge__text">{t("fd.messages.human")}</span>
                          </span>
                        </span>
                      ),
                    },
                    { key: "body", line: 2, header: t("fd.col.text"), render: (m) => <p className="outbox-text" dir="auto" lang={textLang(m.body)}>{m.body}</p> },
                    { key: "time", line: "end", header: t("fd.col.time"), render: (m) => <When at={m.created_at} /> },
                  ]}
                />
              )}
            </>
          )}
        </section>
      )}
    </div>
  );
}
