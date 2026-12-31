import { useLocation } from "react-router";
import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import {
  assignEscalation,
  getClinicianEscalations,
  getClinicians,
  getEscalationView,
  resolveEscalation,
  type ClinicianEscalation,
  type ClinicianOption,
  type EscFilters,
  type EscalationView,
} from "../../api/escalations";
import { ApiError } from "../../api/http";
import { useAuth } from "../../auth/AuthProvider";
import { fmtDateTime } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { Icon } from "../../components/Icon";
import { Button } from "../../components/Button";
import { Loading } from "../../components/Loading";
import { ChatBubble, ChatLog } from "../../components/ChatBubble";
import { Select, TextArea, TextInput } from "../../components/Field";
import { Reasons } from "../../components/Reasons";
import { SeverityPill, StatusBadge, severityTone } from "../../components/StatusBadge";
import { MoreMenu } from "../../components/MoreMenu";
import { RecordList } from "../../components/RecordList";
import { Segmented } from "../../components/Segmented";
import { StatRow } from "../../components/StatRow";
import { Waiting, oldest, useAge } from "../../components/Waiting";
import { Group, byAge, useList } from "../../components/useList";
import { When } from "../../components/When";
import { reasonText } from "../../reasons";
import { ErrorText, UrgencyBadge, staffErrorKey, useStaffToken } from "../frontdesk/shared";
import "./escalations.css";

// Clinician Escalations (owner items E-y / E-z; CLAUDE.md rule 2). Every OPEN escalation,
// including unverified chats and calls, in the server's order: emergencies first, then urgent,
// then review, then NEWEST first (A-6), with server-side filters (date range, channel,
// verified, assigned to). A clinician views the transcript and triage, and - from the list row
// AND from the View panel (A-8) - assigns it ("Assign to me", "Assign to…" an active clinician)
// and closes it with a written reason. Closing writes a NEW resolution row and an audit entry on
// the server; the escalation row never changes. Each row is a card with
// one main button and a menu for the rest, so nothing is ever clipped. Red-flag styling only as icon + text (StatusBadge "redFlag",
// H17-C1).
//
// A-9 (owner 2026-12-23): the filters apply as soon as they change and Refresh reloads the list,
// the open View panel and the clinician list; both show that they did ("Updated hh:mm:ss", the
// count shown, a "filters on" note) and a late answer to an older request never overwrites a
// newer one. A-12: a nurse views and assigns to a named clinician; only a clinician sees "Assign
// to me" and "Close with reason" (the server and the database enforce the same).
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
  return <SeverityPill level={e.severity} escalation />;
}
const isFlag = (e: ClinicianEscalation) => e.severity !== "review";

function Assignee({ e }: { e: Pick<ClinicianEscalation, "assignee" | "assigned_to_me" | "any_clinician"> }) {
  const { t } = useI18n();
  if (e.assignee) return <span dir="auto">{e.assigned_to_me ? t("esc.you") : e.assignee.name}</span>;
  return <span className="muted">{t(e.any_clinician ? "esc.anyClinician" : "esc.unassigned")}</span>;
}

// A-8: the clinician's actions on one OPEN escalation, used in each list row and in the View
// panel. "Close with reason" needs a written reason; the server re-checks the clinician role.
function EscActions({ e, clinicians, where, closeOpen = false, isClinician = true, lead, name = "", onChanged }: {
  e: Pick<ClinicianEscalation, "id" | "assigned_to_me" | "assignee">;
  clinicians: ClinicianOption[];
  where: "row" | "detail";
  closeOpen?: boolean;
  isClinician?: boolean;
  /** Row only: the main button, before the "⋯" menu, and whose row it is. */
  lead?: ReactNode;
  name?: string;
  onChanged: (closed: boolean) => void;
}) {
  const { t } = useI18n();
  const token = useStaffToken();
  const [busy, setBusy] = useState<"assign" | "close" | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [note, setNote] = useState<MessageKey | null>(null);
  const [picking, setPicking] = useState(false);
  const [pick, setPick] = useState("");
  const [pickErr, setPickErr] = useState<string | undefined>();
  const [closing, setClosing] = useState(closeOpen && isClinician);
  const [reason, setReason] = useState("");
  const [reasonErr, setReasonErr] = useState<string | undefined>();
  const tid = (x: string) => `esc-${where}-${x}`;

  async function assign(assigneeId?: string) {
    setBusy("assign");
    setError(null);
    setNote(null);
    try {
      await assignEscalation(token, e.id, assigneeId);
      setPicking(false);
      setNote(assigneeId ? "esc.assignDone" : "esc.assigned");
      onChanged(false);
    } catch (err) {
      setError(errKey(err));
    } finally {
      setBusy(null);
    }
  }

  function submitPick(ev: FormEvent) {
    ev.preventDefault();
    if (!pick) {
      setPickErr(t("esc.error.pick"));
      return;
    }
    setPickErr(undefined);
    void assign(pick);
  }

  async function close(ev: FormEvent) {
    ev.preventDefault();
    if (reason.trim().length < 3) {
      setReasonErr(t("esc.error.reason"));
      return;
    }
    setReasonErr(undefined);
    setBusy("close");
    setError(null);
    try {
      await resolveEscalation(token, e.id, reason.trim());
      setNote("esc.closed");
      onChanged(true);
    } catch (err) {
      setError(errKey(err));
    } finally {
      setBusy(null);
    }
  }

  return (
    // Keys typed here (Enter, arrows in the reason box) must not reach the list row's keyboard
    // navigation (Table rows move focus on ArrowUp/ArrowDown and open on Enter).
    <div className="stack esc-actions" data-testid={tid("actions")} onKeyDown={(ev) => ev.stopPropagation()}>
      <div className="esc-actions__buttons" role="group" aria-label={t("esc.actionsFor")}>
        {where === "row" ? (
          <>
            {lead}
            <MoreMenu
              name={name}
              testId={tid("more")}
              items={[
                ...(isClinician && !e.assigned_to_me ? [{ key: "me", label: t("esc.assignMe"), disabled: busy !== null, testId: tid("assign-me"), onSelect: () => void assign() }] : []),
                { key: "to", label: t("esc.assignTo"), disabled: busy !== null, testId: tid("assign-to"), onSelect: () => setPicking(true) },
                ...(isClinician ? [{ key: "close", label: t("esc.closeWithReason"), disabled: busy !== null, testId: tid("close-open"), onSelect: () => setClosing(true) }] : []),
              ]}
            />
          </>
        ) : (
          <>
        {isClinician && !e.assigned_to_me && (
          <Button variant="secondary" loading={busy === "assign" && !picking} disabled={busy !== null} onClick={() => void assign()} data-testid={tid("assign-me")}>
            {t("esc.assignMe")}
          </Button>
        )}
        <Button variant="secondary" aria-expanded={picking} disabled={busy !== null} onClick={() => setPicking((p) => !p)} data-testid={tid("assign-to")}>
          {t("esc.assignTo")}
        </Button>
        {isClinician && (
          <Button variant="secondary" aria-expanded={closing} disabled={busy !== null} onClick={() => setClosing((c) => !c)} data-testid={tid("close-open")}>
            {t("esc.closeWithReason")}
          </Button>
        )}
          </>
        )}
      </div>
      {!isClinician && where === "detail" && (
        <p className="muted" data-testid="esc-nurse-note">
          {t("esc.nurseNote")}
        </p>
      )}
      {picking && (
        <form className="stack" onSubmit={submitPick} noValidate data-testid={tid("assign-form")}>
          <Select
            label={t("esc.assignTo.label")}
            value={pick}
            error={pickErr}
            onChange={(ev) => setPick(ev.target.value)}
            options={[{ value: "", label: t("esc.assignTo.choose") }, ...clinicians.map((c) => ({ value: c.id, label: c.name }))]}
          />
          <div className="row">
            <Button type="submit" loading={busy === "assign"} disabled={busy !== null}>
              {t("esc.assignTo.confirm")}
            </Button>
            <Button variant="secondary" disabled={busy !== null} onClick={() => setPicking(false)}>
              {t("esc.cancel")}
            </Button>
          </div>
        </form>
      )}
      {closing && isClinician && (
        <form className="stack" onSubmit={close} noValidate data-testid={tid("close-form")}>
          <TextArea label={t("esc.reason")} hint={t("esc.reasonHint")} value={reason} maxLength={2000} rows={3} onChange={(ev) => setReason(ev.target.value)} error={reasonErr} />
          <div className="row">
            <Button type="submit" loading={busy === "close"} disabled={busy !== null}>
              {t("esc.close")}
            </Button>
            {where === "row" && (
              <Button variant="secondary" disabled={busy !== null} onClick={() => setClosing(false)}>
                {t("esc.cancel")}
              </Button>
            )}
          </div>
        </form>
      )}
      <ErrorText k={error} />
      {note && (
        <p role="status" data-testid={where === "detail" ? "esc-note" : tid("note")}>
          {t(note)}
        </p>
      )}
    </div>
  );
}

function Detail({ id, clinicians, isClinician, onChanged, onClose, takeFocus }: { onClose: () => void; /** True once, when a row was just opened (not when the panel reloads). */ takeFocus: () => boolean; id: string; clinicians: ClinicianOption[]; isClinician: boolean; onChanged: (closed: boolean) => void }) {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const [v, setV] = useState<EscalationView | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const ref = useRef<HTMLElement>(null);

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
    void load();
  }, [load]);

  const loaded = v !== null;
  useEffect(() => {
    if (!loaded || !takeFocus()) return;
    ref.current?.querySelector("h2")?.focus({ preventScroll: true });
    ref.current?.scrollIntoView?.({ block: "start", behavior: "smooth" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [loaded]);

  if (!v) {
    return error ? <ErrorText k={error} /> : <Loading />;
  }
  const hid = `esc-${v.id}-h`;
  return (
    <section className="card stack slide-over" aria-labelledby={hid} data-testid="esc-detail" ref={ref} onKeyDown={(ev) => ev.key === "Escape" && onClose()}>
      <button type="button" className="icon-btn slide-over__close" aria-label={t("esc.panel.hide")} title={t("esc.panel.hide")} onClick={onClose}>
        <Icon name="close" />
      </button>
      <h2 id={hid} tabIndex={-1}>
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
          <Reasons codes={v.reason_codes} />
        </Row>
        <Row label={t("esc.col.assignee")} testId="esc-assignee">
          <Assignee e={v} />
        </Row>
        <Row label={t("esc.floor")} testId="esc-floor">
          <UrgencyBadge level={v.floor} />
        </Row>
        {v.conversation_escalations.length > 1 && (
          <Row label={t("esc.related")}>
            <ul className="plain-list">
              {v.conversation_escalations.map((x) => (
                <li key={x.id}>
                  <UrgencyBadge level={x.severity} /> <Reasons codes={x.reason_codes} /> — {t(x.is_open ? "esc.state.open" : "esc.state.closed")}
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
              <bdi>{fmtDateTime(r.created_at, lang)}</bdi> <Reasons codes={r.rationale} />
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
                    {m.input && (
                      <span className="muted input-method" data-testid="input-method">
                        {t(m.input === "typed" ? "fd.call.typed" : "fd.call.key")}
                      </span>
                    )}
            </div>
          ))}
        </ChatLog>
      )}

      <ErrorText k={error} />
      {v.is_open ? (
        <EscActions
          e={v}
          clinicians={clinicians}
          where="detail"
          closeOpen
          isClinician={isClinician}
          onChanged={(closed) => {
            void load();
            onChanged(closed);
          }}
        />
      ) : (
        <p data-testid="esc-resolved">
          {t("esc.resolvedBy", { name: v.resolved_by ?? "—" })} <span dir="auto">{v.resolution_reason}</span>
        </p>
      )}
    </section>
  );
}

const NO_FILTERS: EscFilters = { date_from: "", date_to: "", channel: "", verified: "", assigned: "" };

export function EscalationsPage() {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const [items, setItems] = useState<ClinicianEscalation[] | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const params = new URLSearchParams(useLocation().search);
  const age = useAge();
  const [filter, setFilter] = useState<Filter>(params.get("assigned") === "me" ? "mine" : "all");
  const [filters, setFilters] = useState<EscFilters>(NO_FILTERS);
  const [selected, setSelected] = useState<string | null>(params.get("open")); // ?open=<id>: from the home page
  const [detailRev, setDetailRev] = useState(0);
  const [clinicians, setClinicians] = useState<ClinicianOption[]>([]);
  const [loading, setLoading] = useState(false);
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const isClinician = useAuth().user?.role === "clinician";
  const seq = useRef(0);

  const load = useCallback(async () => {
    const mySeq = ++seq.current; // A-9: only the newest request may update the list
    setLoading(true);
    try {
      const got = await getClinicianEscalations(token, filters);
      if (mySeq !== seq.current) return;
      setItems(got);
      setError(null);
      setUpdatedAt(new Date());
    } catch (err) {
      if (mySeq === seq.current) setError(staffErrorKey(err));
    } finally {
      if (mySeq === seq.current) setLoading(false);
    }
  }, [token, filters]);

  useEffect(() => {
    void load();
    const h = window.setInterval(() => void load(), 15_000);
    return () => window.clearInterval(h);
  }, [load]);

  const loadClinicians = useCallback(() => {
    getClinicians(token)
      .then(setClinicians)
      .catch(() => setClinicians([]));
  }, [token]);
  useEffect(() => loadClinicians(), [loadClinicians]);

  function refresh() {
    void load();
    loadClinicians();
    setDetailRev((r) => r + 1); // the open View panel reloads too
  }
  const filtersOn = Object.values(filters).some((v) => v !== "");

  const setF = (k: keyof EscFilters) => (e: { target: { value: string } }) => setFilters((f) => ({ ...f, [k]: e.target.value }));
  const mine = items?.filter((i) => i.assigned_to_me) ?? [];
  const rows = filter === "mine" ? mine : (items ?? []);
  // The server's order stays (emergencies first): no sorting here.
  const review = (i: ClinicianEscalation) => i.severity === "review";
  const unassigned = (i: ClinicianEscalation) => !i.assignee;
  const longest = oldest(rows, (i) => i.raised_at);
  const count = (f: (i: ClinicianEscalation) => boolean) => rows.filter(f).length;
  const { shown, toolbar, nothing, pick } = useList(rows, {
    quick: { flags: isFlag, review, unassigned, longest: (i) => i.id === longest?.id },
    startQuick: params.get("show"),
    text: (i) => `${i.patient?.name ?? t("esc.unverified")} ${i.reason_codes.map((c) => reasonText(c, t)).join(" ")}`,
    searchLabel: t("esc.search"),
    filters: [{ key: "level", label: t("esc.col.severity"), get: (i) => i.severity, name: (v) => t(`urgency.${v}` as MessageKey) }],
  });
  const opener = useRef<HTMLElement | null>(null);
  const fresh = useRef(selected !== null);
  function view(id: string) {
    opener.current = document.activeElement as HTMLElement | null;
    fresh.current = true;
    setSelected(id);
  }

  return (
    <div className="stack fd-page">
      <div className="row page-head">
        <h1>{t("page.clinician.escalations.title")}</h1>
        <Button variant="secondary" icon={<Icon name="refresh" />} loading={loading} onClick={refresh} data-testid="esc-refresh">
          {t("fd.refresh")}
        </Button>
      </div>
      <p className="muted">{t("page.clinician.escalations.body")}</p>
      {!isClinician && <p className="muted" data-testid="esc-nurse-intro">{t("esc.nurseNote")}</p>}
      {items && (
        <StatRow
          label={t("stats.label")}
          items={[
            { key: "flags", icon: "flag", label: t("home.desk.redFlags"), n: count(isFlag), flag: count(isFlag) > 0, ...pick("flags") },
            { key: "unassigned", icon: "addPerson", label: t("stats.unassigned"), n: count(unassigned), ...pick("unassigned") },
            ...(isClinician ? [{ key: "mine", icon: "person" as const, label: t("home.clinical.mine"), n: mine.length, pressed: filter === "mine", onClick: () => setFilter(filter === "mine" ? "all" : "mine") }] : []),
            { key: "review", icon: "review", label: t("fd.review.label"), n: count(review), ...pick("review") },
            { key: "longest", icon: "clock", label: t("stats.longest"), n: (longest && age(longest.raised_at)) ?? 0, ...pick("longest") },
          ]}
        />
      )}
      <div>
        <Segmented
          label={t("esc.filter")}
          value={filter}
          onChange={setFilter}
          options={[
            { value: "all", label: t("esc.filter.all", { n: items?.length ?? 0 }) },
            ...(isClinician ? [{ value: "mine" as const, label: t("esc.filter.mine", { n: mine.length }), testId: "esc-filter-mine" }] : []),
          ]}
        />
      </div>
      <fieldset className="esc-filters toolbar" data-testid="esc-filters">
        <legend>{t("esc.filters")}</legend>
        <TextInput kind="date" label={t("esc.filter.from")} value={filters.date_from} onChange={setF("date_from")} data-testid="esc-f-from" />
        <TextInput kind="date" label={t("esc.filter.to")} value={filters.date_to} onChange={setF("date_to")} data-testid="esc-f-to" />
        <Select
          label={t("esc.filter.channel")}
          value={filters.channel}
          onChange={setF("channel")}
          data-testid="esc-f-channel"
          options={[
            { value: "", label: t("esc.filter.channel.all") },
            { value: "chat", label: t("esc.channel.chat") },
            { value: "voice", label: t("esc.channel.voice") },
          ]}
        />
        <Select
          label={t("esc.filter.verified")}
          value={filters.verified}
          onChange={setF("verified")}
          data-testid="esc-f-verified"
          options={[
            { value: "", label: t("esc.filter.verified.all") },
            { value: "true", label: t("esc.filter.verified.yes") },
            { value: "false", label: t("esc.filter.verified.no") },
          ]}
        />
        <Select
          label={t("esc.filter.assigned")}
          value={filters.assigned}
          onChange={setF("assigned")}
          data-testid="esc-f-assigned"
          options={[
            { value: "", label: t("esc.filter.assigned.any") },
            ...(isClinician ? [{ value: "me", label: t("esc.filter.assigned.me") }] : []),
            { value: "unassigned", label: t("esc.filter.assigned.none") },
            ...clinicians.map((c) => ({ value: c.id, label: c.name })),
          ]}
        />
        <div className="esc-filters__clear">
          <Button variant="secondary" disabled={!filtersOn} onClick={() => setFilters(NO_FILTERS)} data-testid="esc-f-clear">
            {t("esc.filter.clear")}
          </Button>
        </div>
      </fieldset>
      {updatedAt && (
        <p className="muted" role="status" data-testid="esc-updated">
          {t(filtersOn ? "esc.updatedFiltered" : "esc.updated", { time: updatedAt.toLocaleTimeString(lang === "ur" ? "ur-PK" : "en-GB"), n: rows.length })}
        </p>
      )}
      <ErrorText k={error} />
      {rows.length > 0 && toolbar}
      {selected && (
        <Detail
          key={`${selected}:${detailRev}`}
          id={selected}
          clinicians={clinicians}
          isClinician={isClinician}
          onChanged={() => void load()}
          onClose={() => {
            setSelected(null);
            opener.current?.focus();
          }}
          takeFocus={() => {
            const yes = fresh.current;
            fresh.current = false;
            return yes;
          }}
        />
      )}
      {items === null ? (
        !error && (
          <Loading />
        )
      ) : rows.length === 0 ? (
        <p className="empty-state">{t(filter === "mine" ? "esc.emptyMine" : "esc.empty")}</p>
      ) : shown.length === 0 ? (
        nothing
      ) : (
        byAge(shown, (i) => i.raised_at).map(([part, list]) => {
          const name = t(part === "new" ? "group.newToday" : "group.older");
          return (
            <Group key={part} title={name} n={list.length} flags={list.filter(isFlag).length}>
              <RecordList
                caption={`${t(filter === "mine" ? "esc.captionMine" : "esc.caption")}: ${name}`}
                rows={list}
                rowKey={(i) => i.id}
                onOpen={(i) => view(i.id)}
                selected={selected}
                tone={(i) => severityTone(i.severity, true)}
                columns={[
                  { key: "reasons", line: 1, header: t("esc.col.reasons"), render: (i) => (i.reason_codes.length ? <Reasons codes={i.reason_codes} /> : t("fd.redflag.noReason")) },
                  { key: "severity", line: 1, header: t("esc.col.severity"), render: (i) => <Severity e={i} /> },
                  { key: "patient", line: 2, header: t("esc.col.patient"), render: (i) => (i.patient?.name ? <span dir="auto">{i.patient.name}</span> : <StatusBadge kind="unverified" />) },
                  { key: "channel", line: 2, header: t("esc.col.channel"), render: (i) => t(i.conversation_channel === "voice" ? "esc.channel.voice" : "esc.channel.chat") },
                  { key: "raised", line: 2, header: t("esc.col.raised"), render: (i) => <When at={i.raised_at} /> },
                  { key: "age", line: 2, header: t("age.label"), render: (i) => <Waiting since={i.raised_at} /> },
                  {
                    key: "triage",
                    line: 2,
                    header: t("esc.col.triage"),
                    render: (i) =>
                      i.triage ? (
                        <>
                          {t("esc.col.triage")}: {t(`urgency.${i.triage.urgency}` as MessageKey)} ({t(i.triage.state === "approved" ? "esc.triage.confirmed" : "esc.triage.draft")})
                        </>
                      ) : null,
                  },
                  { key: "assignee", line: 2, header: t("esc.col.assignee"), render: (i) => <>{t("esc.col.assignee")}: <Assignee e={i} /></> },
                  {
                    key: "actions",
                    line: "end",
                    header: t("esc.col.actions"),
                    render: (i) => (
                      <EscActions
                        e={i}
                        clinicians={clinicians}
                        where="row"
                        isClinician={isClinician}
                        name={i.patient?.name ?? t("esc.unverified")}
                        lead={
                          <Button variant="secondary" className="btn--sm" aria-pressed={selected === i.id} onClick={() => view(i.id)} data-testid="esc-view">
                            {t("esc.view")}
                          </Button>
                        }
                        onChanged={() => {
                          void load();
                          setDetailRev((r) => r + 1);
                        }}
                      />
                    ),
                  },
                ]}
              />
            </Group>
          );
        })
      )}
    </div>
  );
}
