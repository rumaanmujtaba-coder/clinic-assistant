import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from "react";
import {
  assignEscalation,
  getClinicianEscalations,
  getEscalationView,
  resolveEscalation,
  type ClinicianEscalation,
  type EscalationView,
} from "../../api/escalations";
import { ApiError } from "../../api/http";
import { fmtDateTime } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { Button } from "../../components/Button";
import { ChatBubble, ChatLog } from "../../components/ChatBubble";
import { TextArea } from "../../components/Field";
import { StatusBadge } from "../../components/StatusBadge";
import { Table } from "../../components/Table";
import { ErrorText, UrgencyBadge, staffErrorKey, useStaffToken } from "../frontdesk/shared";

// Clinician Escalations (owner items E-y / E-z; CLAUDE.md rule 2). Every OPEN escalation,
// including unverified chats and calls, in the server's order: emergencies first, then urgent,
// then review, then oldest. A clinician views the transcript and triage, takes an escalation
// ("assign to me") and closes it with a written reason. Closing writes a NEW resolution row and
// an audit entry on the server; the escalation row never changes. Red-flag styling only as
// icon + text (StatusBadge "redFlag", H17-C1).
type Filter = "all" | "mine";

function errKey(err: unknown): MessageKey {
  if (err instanceof ApiError && err.status === 409) return "esc.error.closed";
  return staffErrorKey(err);
}

function Row({ label, children, testId }: { label: string; children: ReactNode; testId?: string }) {
  return (
    <div className="kv__row" data-testid={testId}>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function Severity({ e }: { e: Pick<ClinicianEscalation, "severity"> }) {
  return (
    <span className="row">
      {e.severity === "emergency" && <StatusBadge kind="redFlag" />}
      <UrgencyBadge level={e.severity} />
    </span>
  );
}

function Detail({ id, onChanged }: { id: string; onChanged: (closed: boolean) => void }) {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const [v, setV] = useState<EscalationView | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [reason, setReason] = useState("");
  const [reasonErr, setReasonErr] = useState<string | undefined>();
  const [busy, setBusy] = useState<"assign" | "close" | null>(null);
  const [note, setNote] = useState<MessageKey | null>(null);

  const load = useCallback(async () => {
    try {
      setV(await getEscalationView(token, id));
      setError(null);
    } catch (err) {
      setError(staffErrorKey(err));
    }
  }, [token, id]);

  useEffect(() => {
    setV(null);
    setReason("");
    setNote(null);
    void load();
  }, [load]);

  async function assignMe() {
    setBusy("assign");
    setNote(null);
    try {
      await assignEscalation(token, id);
      setNote("esc.assigned");
      await load();
      onChanged(false);
    } catch (err) {
      setError(errKey(err));
    } finally {
      setBusy(null);
    }
  }

  async function close(e: FormEvent) {
    e.preventDefault();
    if (reason.trim().length < 3) {
      setReasonErr(t("esc.error.reason"));
      return;
    }
    setReasonErr(undefined);
    setBusy("close");
    try {
      await resolveEscalation(token, id, reason.trim());
      setNote("esc.closed");
      await load();
      onChanged(true);
    } catch (err) {
      setError(errKey(err));
    } finally {
      setBusy(null);
    }
  }

  if (!v) {
    return error ? <ErrorText k={error} /> : <p className="muted" role="status">{t("common.loading")}</p>;
  }
  const hid = `esc-${v.id}-h`;
  return (
    <section className="card stack" aria-labelledby={hid} data-testid="esc-detail">
      <h2 id={hid}>
        {v.patient?.name ? <span dir="auto">{v.patient.name} · <bdi>{v.patient.mrn}</bdi></span> : t("esc.unverified")}
      </h2>
      <dl className="kv">
        <Row label={t("esc.col.severity")}>
          <Severity e={v} />
        </Row>
        <Row label={t("esc.col.raised")}>
          <bdi>{fmtDateTime(v.raised_at, lang)}</bdi>
        </Row>
        <Row label={t("esc.col.channel")}>{t(v.conversation_channel === "voice" ? "esc.channel.voice" : "esc.channel.chat")}</Row>
        <Row label={t("esc.col.reasons")}>
          <code>{v.reason_codes.join(", ")}</code>
        </Row>
        <Row label={t("esc.col.assignee")} testId="esc-assignee">
          {v.assignee ? <span dir="auto">{v.assigned_to_me ? t("esc.you") : v.assignee.name}</span> : t("esc.unassigned")}
        </Row>
        <Row label={t("esc.floor")} testId="esc-floor">
          <UrgencyBadge level={v.floor} />
        </Row>
        {v.conversation_escalations.length > 1 && (
          <Row label={t("esc.related")}>
            <ul className="plain-list">
              {v.conversation_escalations.map((x) => (
                <li key={x.id}>
                  <UrgencyBadge level={x.severity} /> <code>{x.reason_codes.join(", ")}</code> — {t(x.is_open ? "esc.state.open" : "esc.state.closed")}
                </li>
              ))}
            </ul>
          </Row>
        )}
      </dl>

      <h3>{t("esc.triage")}</h3>
      {v.triage_results.length === 0 ? (
        <p className="muted">{t("esc.noTriage")}</p>
      ) : (
        <ul className="plain-list" data-testid="esc-triage">
          {v.triage_results.map((r) => (
            <li key={r.id}>
              <UrgencyBadge level={r.urgency} /> <span className="muted">({t(r.state === "approved" ? "esc.triage.confirmed" : r.state === "draft" ? "esc.triage.draft" : "esc.triage.other")})</span>{" "}
              <bdi>{fmtDateTime(r.created_at, lang)}</bdi> <code>{r.rationale.join("; ")}</code>
            </li>
          ))}
        </ul>
      )}

      <h3>{t("esc.transcript")}</h3>
      {v.messages.length === 0 ? (
        <p className="muted">{t("esc.noTranscript")}</p>
      ) : (
        <ChatLog label={t("esc.transcript")}>
          {v.messages.map((m) => (
            <div key={m.id} className={m.unclear ? "bubble-unclear" : undefined}>
              <ChatBubble author={m.role} text={m.unclear ? t("fd.call.unclear") : m.text} time={fmtDateTime(m.created_at, lang)} staffName={m.author ?? ""} />
            </div>
          ))}
        </ChatLog>
      )}

      <ErrorText k={error} />
      {note && <p role="status" data-testid="esc-note">{t(note)}</p>}
      {v.is_open ? (
        <>
          {!v.assigned_to_me && (
            <div className="row">
              <Button variant="secondary" loading={busy === "assign"} disabled={busy !== null} onClick={() => void assignMe()}>
                {t("esc.assignMe")}
              </Button>
            </div>
          )}
          <form className="stack" onSubmit={close} noValidate>
            <TextArea label={t("esc.reason")} hint={t("esc.reasonHint")} value={reason} maxLength={2000} rows={3} onChange={(e) => setReason(e.target.value)} error={reasonErr} />
            <div className="row">
              <Button type="submit" loading={busy === "close"} disabled={busy !== null}>
                {t("esc.close")}
              </Button>
            </div>
          </form>
        </>
      ) : (
        <p data-testid="esc-resolved">
          {t("esc.resolvedBy", { name: v.resolved_by ?? "—" })} <span dir="auto">{v.resolution_reason}</span>
        </p>
      )}
    </section>
  );
}

export function EscalationsPage() {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const [items, setItems] = useState<ClinicianEscalation[] | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [selected, setSelected] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setItems(await getClinicianEscalations(token));
      setError(null);
    } catch (err) {
      setError(staffErrorKey(err));
    }
  }, [token]);

  useEffect(() => {
    void load();
    const h = window.setInterval(() => void load(), 15_000);
    return () => window.clearInterval(h);
  }, [load]);

  const mine = items?.filter((i) => i.assigned_to_me) ?? [];
  const rows = filter === "mine" ? mine : (items ?? []);

  return (
    <div className="stack fd-page">
      <div className="row page-head">
        <h1>{t("page.clinician.escalations.title")}</h1>
        <Button variant="secondary" onClick={() => void load()}>
          {t("fd.refresh")}
        </Button>
      </div>
      <p className="muted">{t("page.clinician.escalations.body")}</p>
      <div className="row" role="group" aria-label={t("esc.filter")}>
        <Button variant={filter === "all" ? "primary" : "secondary"} aria-pressed={filter === "all"} onClick={() => setFilter("all")}>
          {t("esc.filter.all", { n: items?.length ?? 0 })}
        </Button>
        <Button variant={filter === "mine" ? "primary" : "secondary"} aria-pressed={filter === "mine"} onClick={() => setFilter("mine")} data-testid="esc-filter-mine">
          {t("esc.filter.mine", { n: mine.length })}
        </Button>
      </div>
      <ErrorText k={error} />
      {items === null ? (
        !error && (
          <p className="muted" role="status">
            {t("common.loading")}
          </p>
        )
      ) : rows.length === 0 ? (
        <p className="empty-state">{t(filter === "mine" ? "esc.emptyMine" : "esc.empty")}</p>
      ) : (
        <Table
          caption={t(filter === "mine" ? "esc.captionMine" : "esc.caption")}
          rows={rows}
          rowKey={(i) => i.id}
          onRowActivate={(i) => setSelected(i.id)}
          columns={[
            { key: "severity", header: t("esc.col.severity"), render: (i) => <Severity e={i} /> },
            { key: "raised", header: t("esc.col.raised"), render: (i) => <bdi>{fmtDateTime(i.raised_at, lang)}</bdi> },
            { key: "patient", header: t("esc.col.patient"), render: (i) => (i.patient?.name ? <span dir="auto">{i.patient.name}</span> : <StatusBadge kind="unverified" />) },
            { key: "channel", header: t("esc.col.channel"), render: (i) => t(i.conversation_channel === "voice" ? "esc.channel.voice" : "esc.channel.chat") },
            { key: "reasons", header: t("esc.col.reasons"), render: (i) => <code>{i.reason_codes.join(", ")}</code> },
            {
              key: "triage",
              header: t("esc.col.triage"),
              render: (i) =>
                i.triage ? (
                  <span>
                    <UrgencyBadge level={i.triage.urgency} /> <span className="muted">({t(i.triage.state === "approved" ? "esc.triage.confirmed" : "esc.triage.draft")})</span>
                  </span>
                ) : (
                  <span className="muted">{t("fd.none")}</span>
                ),
            },
            { key: "assignee", header: t("esc.col.assignee"), render: (i) => (i.assignee ? <span dir="auto">{i.assigned_to_me ? t("esc.you") : i.assignee.name}</span> : <span className="muted">{t("esc.unassigned")}</span>) },
            {
              key: "open",
              header: t("esc.col.actions"),
              render: (i) => (
                <Button variant="secondary" aria-pressed={selected === i.id} onClick={() => setSelected(i.id)} data-testid="esc-view">
                  {t("esc.view")}
                </Button>
              ),
            },
          ]}
        />
      )}
      {selected && <Detail id={selected} onChanged={() => void load()} />}
    </div>
  );
}
