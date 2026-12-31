import { useCallback, useEffect, useState, type FormEvent } from "react";
import { chatsNeedingStaff } from "../../layouts/deskCounts";
import { useLocation } from "react-router";
import { QUICK_REPLY_KEYS, addToCallbacks, getStaffChat, handBack, listChats, staffQuickReply, staffSay, takeOver, type QuickReplyKey } from "../../api/chat";
import { ApiError } from "../../api/http";
import type { ChatSummary, DrugNames, MessageCheck, StaffChatView } from "../../api/types";
import { fmtDateTime } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { AlertBanner } from "../../components/AlertBanner";
import { Button } from "../../components/Button";
import { Icon } from "../../components/Icon";
import { Loading } from "../../components/Loading";
import { ChatBubble, ChatLog } from "../../components/ChatBubble";
import { TextArea } from "../../components/Field";
import { StatRow } from "../../components/StatRow";
import { SeverityPill, severityTone } from "../../components/StatusBadge";
import { useList } from "../../components/useList";
import { When } from "../../components/When";
import { EscalationBanner } from "./EscalationBanner";
import { groupEscalations } from "./escalationGroups";
import { isRedFlag } from "./escalationGroups";
import { ErrorText, TriageBadge, staffErrorKey, useStaffToken } from "./shared";

// Live patient chats (ADR 0023 §4). The list is shown in the server's order: escalated chats
// first by severity, then chats that asked for a person, then the most recent. Staff can take a
// chat over (the AI pauses), write messages (staff-message checks: deterministic detectors, then
// guard B; fail closed) and hand it back to the assistant. Quick replies (chats only): a closed list
// of approved templates, always offered while staff own a chat, because they need no runtime
// guard B check and so still work when typed messages fail closed (guard unavailable).
// A-3: an ended call (hang-up) or idle chat shows "Ended"; take-over and sending are off (the
// server refuses them too: 409 conversation_ended) and "Call patient" / "Add to callback queue"
// are offered instead.
const URDU_REFUSAL: Record<string, MessageKey> = {
  "voice.urdu_mixed_script": "fd.chat.voice.urdu.mixed",
  "voice.urdu_unsupported_character": "fd.chat.voice.urdu.character",
  "voice.urdu_unfamiliar_words": "fd.chat.voice.urdu.unfamiliar",
  "voice.urdu_empty": "fd.chat.voice.urdu.empty",
};

export function ConversationsPage() {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const [list, setList] = useState<ChatSummary[] | null>(null);
  const { search } = useLocation();
  // ?c=<id>: opened from the Live queue or the Callback queue (ADR 0030 §5)
  const [sel, setSel] = useState<string | null>(new URLSearchParams(search).get("c"));
  const [view, setView] = useState<StaffChatView | null>(null);
  const [body, setBody] = useState("");
  const [blocked, setBlocked] = useState<string | null>(null);
  const [sent, setSent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<MessageKey | null>(null);
  const [refused, setRefused] = useState<string | null>(null); // conversation id whose hand-back was refused
  const [guardDown, setGuardDown] = useState(false); // the last typed message failed: check unavailable
  const [quick, setQuick] = useState<"sent" | "blocked" | null>(null);
  const [endedRefused, setEndedRefused] = useState<string | null>(null); // conversation id
  const [showEnded, setShowEnded] = useState(false); // L-1: ended chats are hidden until asked for
  const [callback, setCallback] = useState<"queued" | "already_queued" | null>(null);

  const load = useCallback(async () => {
    try {
      setList(await listChats(token));
      if (sel) setView(await getStaffChat(token, sel));
      setError(null);
    } catch (err) {
      setError(staffErrorKey(err));
    }
  }, [token, sel]);

  useEffect(() => {
    void load();
    // A call's transcript is live: poll faster while a call is open (ADR 0026 §8).
    const h = window.setInterval(() => void load(), view?.channel === "voice" ? 2000 : 3000);
    return () => window.clearInterval(h);
  }, [load, view?.channel]);

  async function run(fn: () => Promise<StaffChatView>) {
    setBusy(true);
    setError(null);
    try {
      setView(await fn());
      void load();
    } catch (err) {
      // D-b: a refused hand-back says why (an emergency is open), not a generic error. Kept in
      // its own state: the poll clears `error` on every successful refresh.
      if (err instanceof ApiError && err.status === 409 && err.detail === "emergency_open") setRefused(sel);
      else if (isEnded(err)) endedNow();
      else setError(staffErrorKey(err));
    } finally {
      setBusy(false);
    }
  }

  // A-3: the conversation ended between the last refresh and the click (the server said so).
  const isEnded = (err: unknown) => err instanceof ApiError && err.status === 409 && err.detail === "conversation_ended";
  function endedNow() {
    setEndedRefused(sel);
    void load();
  }

  async function queueCallback() {
    if (!sel) return;
    setBusy(true);
    try {
      const r = await addToCallbacks(token, sel);
      setView(r);
      setCallback(r.status);
    } catch (err) {
      setError(staffErrorKey(err));
    } finally {
      setBusy(false);
    }
  }

  async function send(e: FormEvent) {
    e.preventDefault();
    if (!sel || !body.trim()) return;
    setBusy(true);
    setBlocked(null);
    setSent(false);
    try {
      const r = await staffSay(token, sel, body.trim());
      setView(r);
      if (r.status === "sent") {
        setBody("");
        setSent(true);
      } else setBlocked(r.reason ?? t("fd.chat.blockedGeneric"));
      setGuardDown(r.status === "blocked" && r.block_kind === "unavailable");
    } catch (err) {
      if (isEnded(err)) endedNow();
      else if (err instanceof ApiError && err.status === 422 && err.detail === "voice_english_only") setBlocked(t("fd.chat.voice.englishOnly"));
      else if (err instanceof ApiError && err.status === 422 && err.detail === "voice_urdu_not_convertible") {
        // K-3 (ADR 0039 §9): the reason the Urdu text cannot be spoken, in the console's language.
        setBlocked(t(URDU_REFUSAL[String(err.info?.reason_code ?? "")] ?? "fd.chat.voice.urdu.other"));
      } else setError(staffErrorKey(err));
    } finally {
      setBusy(false);
    }
  }

  async function sendQuick(key: QuickReplyKey) {
    if (!sel) return;
    setBusy(true);
    setQuick(null);
    setSent(false);
    try {
      const r = await staffQuickReply(token, sel, key);
      setView(r);
      setQuick(r.status);
    } catch (err) {
      if (isEnded(err)) endedNow();
      else setError(staffErrorKey(err));
    } finally {
      setBusy(false);
    }
  }

  const pending = view?.escalations.filter((e) => e.open && e.actions.length === 0) ?? [];
  // A call or chat with an open emergency stays with staff (ADR 0026 §8; owner item D-b): the
  // server refuses the hand-back too (409 emergency_open, audited).
  const handBackBlocked = !!view && view.escalations.some((e) => e.open && e.severity === "emergency");
  const ended = !!view?.ended;
  // L-1: active first (the server's order); ended ones only with "Show ended", except the one
  // that is open now. Their open escalations stay on the Escalations page.
  const endedChats = (list ?? []).filter((c) => c.ended);
  const listed = [...(list ?? []).filter((c) => !c.ended), ...endedChats.filter((c) => showEnded || c.id === sel)];
  const answers = (c: ChatSummary) => (c.ended ? "ended" : c.mode);
  // The server's order stays (escalated first): no sorting here.
  const flag = (c: ChatSummary) => !c.ended && c.escalated && isRedFlag(c.urgency);
  const needs = (c: ChatSummary) => chatsNeedingStaff([c]).length > 0;
  const human = (c: ChatSummary) => !c.ended && c.mode === "human";
  const ai = (c: ChatSummary) => !c.ended && c.mode === "ai";
  const call = (c: ChatSummary) => !c.ended && c.channel === "voice";
  const count = (f: (c: ChatSummary) => boolean) => (list ?? []).filter(f).length;
  const { shown, toolbar, nothing, pick } = useList(list === null ? null : listed, {
    quick: { flags: flag, needs, human, ai, call },
    startQuick: new URLSearchParams(search).get("show"),
    text: (c) => `${c.patient_name ?? t("fd.redflag.unverified")} ${c.mrn ?? ""}`,
    searchLabel: t("fd.chat.search"),
    filters: [
      { key: "urgency", label: t("fd.col.urgency"), get: (c) => (c.urgency === "routine" ? "info" : c.urgency), name: (v) => t(`urgency.${v}` as MessageKey) },
      { key: "channel", label: t("esc.col.channel"), get: (c) => c.channel ?? "chat", name: (v) => t(v === "voice" ? "fd.call.badge" : "esc.channel.chat") },
      { key: "mode", label: t("fd.chat.mode"), get: answers, name: (v) => t(v === "ended" ? "fd.chat.ended" : v === "human" ? "fd.chat.modeHuman" : "fd.chat.modeAi") },
    ],
  });

  return (
    <div className="stack fd-page">
      <div className="row page-head">
        <h1>{t("page.frontdesk.conversations.title")}</h1>
        <Button variant="secondary" icon={<Icon name="refresh" />} onClick={() => void load()}>
          {t("fd.refresh")}
        </Button>
      </div>
      <p className="muted">{t("page.frontdesk.conversations.body")}</p>
      <ErrorText k={error} />
      {list && (
        <StatRow
          label={t("stats.label")}
          items={[
            { key: "flags", icon: "flag", label: t("stats.redFlagChats"), n: count(flag), flag: count(flag) > 0, ...pick("flags") },
            { key: "needs", icon: "hourglass", label: t("home.desk.chats"), n: count(needs), ...pick("needs") },
            { key: "human", icon: "taken", label: t("stats.withStaff"), sub: t("stats.withStaff.sub"), n: count(human), ...pick("human") },
            { key: "ai", icon: "bot", label: t("stats.withAssistant"), n: count(ai), ...pick("ai") },
            { key: "call", icon: "phone", label: t("stats.callsNow"), n: count(call), ...pick("call") },
          ]}
        />
      )}
      <div className="fd-split">
        <section aria-labelledby="conv-list-h" className="stack">
          <h2 id="conv-list-h">{t("fd.chat.list")}</h2>
          {list === null ? (
            <Loading />
          ) : (
            <>
            {endedChats.length > 0 && (
              <label className="switch-row">
                <input type="checkbox" className="switch" checked={showEnded} onChange={(e) => setShowEnded(e.target.checked)} data-testid="conv-show-ended" />
                <span>
                  {t("fd.chat.showEnded", { n: endedChats.length })}
                  {endedChats.some((c) => c.escalated) && ` · ${t("fd.chat.endedEscalated", { n: endedChats.filter((c) => c.escalated).length })}`}
                </span>
              </label>
            )}
            {toolbar}
            {listed.length === 0 ? (
            <p className="empty-state">{t(list.length === 0 ? "fd.chat.none" : "fd.chat.noneActive")}</p>
            ) : shown.length === 0 ? (
              nothing
            ) : (
            <ul className="conv-list" data-testid="conv-list">
              {shown.map((c) => (
                <li key={c.id}>
                  <button
                    type="button"
                    className={`conv-item${sel === c.id ? " conv-item--active" : ""}`}
                    aria-current={sel === c.id || undefined}
                    data-escalated={c.escalated || undefined}
                    data-tone={severityTone(c.urgency, c.escalated)}
                    onClick={() => {
                      setSel(c.id);
                      setBlocked(null);
                      setSent(false);
                      setQuick(null);
                      setGuardDown(false);
                      setEndedRefused(null);
                      setCallback(null);
                      void getStaffChat(token, c.id).then(setView, (err) => setError(staffErrorKey(err)));
                    }}
                  >
                    <span className="conv-item__top">
                      <span dir="auto" className="conv-item__name">{c.patient_name ?? t("fd.redflag.unverified")}</span>
                      <When at={c.last_activity} />
                    </span>{" "}
                    {c.urgency !== "routine" && <><SeverityPill level={c.urgency} escalation={c.escalated} />{" "}</>}
                    <span className="muted conv-item__meta">
                      {c.mrn && <><bdi className="nowrap">{c.mrn}</bdi>{" · "}</>}
                      {c.triage && <><TriageBadge level={c.triage} confirmed={Boolean(c.triage_confirmed)} />{" · "}</>}
                      {c.channel === "voice" ? `${t("fd.call.badge")} · ` : ""}
                      <span data-testid={c.ended ? "conv-ended" : undefined}>{t(c.ended ? "fd.chat.ended" : c.mode === "human" ? "fd.chat.modeHuman" : "fd.chat.modeAi")}</span>
                      {c.waiting_staff ? ` · ${t("fd.waitingStaff")}` : c.needs_staff && !c.escalated ? ` · ${t("fd.chat.needsStaff")}` : ""}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
            )}
            </>
          )}
        </section>

        <section aria-labelledby="conv-view-h" className="card stack conv-view" data-testid="conv-view">
          <h2 id="conv-view-h">{t("fd.chat.view")}</h2>
          {!view ? (
            <p className="empty-state">{t("fd.chat.pick")}</p>
          ) : (
            <>
              {groupEscalations(pending.map((e) => ({ ...e, patient: view.patient ? `${view.patient.name} (${view.patient.mrn})` : null, conversation_id: view.id }))).map((g) => (
                <EscalationBanner
                  key={g.key}
                  group={g}
                  onDone={() => void getStaffChat(token, view.id).then(setView)}
                />
              ))}
              <div className="conv-bar">
              <p className="conv-mode">
                <strong>{t("fd.chat.mode")}:</strong> <span className={`badge${!ended && view.mode === "human" ? " badge--accent" : ""}`} data-testid="conv-mode">{t(ended ? "fd.chat.ended" : view.mode === "human" ? "fd.chat.modeHuman" : "fd.chat.modeAi")}</span>
              </p>
                {view.mode === "ai" ? (
                  <Button loading={busy} disabled={ended} onClick={() => void run(() => takeOver(token, view.id))} data-testid="conv-takeover">
                    {t("fd.chat.takeOver")}
                  </Button>
                ) : (
                  <Button variant="secondary" loading={busy} disabled={handBackBlocked} onClick={() => void run(() => handBack(token, view.id))} data-testid="conv-handback">
                    {t("fd.chat.handBack")}
                  </Button>
                )}
              </div>
              {ended && (
                <EndedPanel
                  view={view}
                  busy={busy}
                  refused={endedRefused === view.id}
                  callback={callback}
                  onCallback={() => void queueCallback()}
                />
              )}
              {refused === view.id && view.mode === "human" && (
                <p className="field__error" role="alert" data-testid="handback-refused">
                  {t("fd.chat.handbackRefused")}
                </p>
              )}
              {handBackBlocked && view.mode === "human" && (
                <p className="muted" data-testid="handback-blocked">
                  {t(view.channel === "voice" ? "fd.call.handbackBlocked" : "fd.chat.handbackBlocked")}
                </p>
              )}
              <ChatLog label={t("fd.chat.transcript")}>
                {view.messages.map((m) => (
                  <div key={m.id} className={m.unclear ? "bubble-unclear" : undefined} data-testid={m.unclear ? "unclear-audio" : undefined}>
                    {/* ADR 0030 §4: unclear call audio is never acted on; staff see a greyed label */}
                    <ChatBubble author={m.role} text={m.unclear ? t("fd.call.unclear") : m.text} time={fmtDateTime(m.created_at, lang)} staffName={m.author ?? ""} />
                    {m.input && (
                      <span className="muted input-method" data-testid="input-method">
                        {t(m.input === "typed" ? "fd.call.typed" : "fd.call.key")}
                      </span>
                    )}
                    {m.drug_names && <DrugNameNote dn={m.drug_names} />}
                    {m.checks && m.checks.length > 0 && <ChecksNote checks={m.checks} />}
                  </div>
                ))}
              </ChatLog>
              {view.mode === "human" && !ended && (
                <form className="stack composer" onSubmit={send} noValidate>
                  <TextArea label={t("fd.chat.message")} hint={t(view.channel === "voice" ? "fd.call.messageHint" : "fd.chat.messageHint")} value={body} maxLength={1000} onChange={(e) => setBody(e.target.value)} rows={3} />
                  {blocked && (
                    <div data-testid="staff-blocked">
                      <AlertBanner kind="warning" title={t("fd.chat.blocked")}>
                        <span dir="auto">{blocked}</span>
                      </AlertBanner>
                    </div>
                  )}
                  {sent && <p className="saved-note" role="status">{t("fd.chat.sent")}</p>}
                  <Button type="submit" loading={busy}>
                    {t("fd.chat.send")}
                  </Button>
                </form>
              )}
              {view.mode === "human" && !ended && (
                <section className={`stack${guardDown ? " card" : ""}`} aria-labelledby="quick-h" data-testid="quick-replies">
                  <h3 id="quick-h">{t("fd.chat.quick.title")}</h3>
                  <p className="muted">{t("fd.chat.quick.hint")}</p>
                  <div className="row">
                    {QUICK_REPLY_KEYS.map((k) => (
                      <Button key={k} variant={guardDown ? "primary" : "secondary"} loading={busy} data-testid={`quick-${k}`} onClick={() => void sendQuick(k)}>
                        {t(k === "staff.quick.call_shortly" ? "fd.chat.quick.call_shortly" : "fd.chat.quick.please_hold")}
                      </Button>
                    ))}
                  </div>
                  {quick === "sent" && <p className="saved-note" role="status">{t("fd.chat.quick.sent")}</p>}
                  {quick === "blocked" && (
                    <p className="field__error" role="alert">
                      {t("fd.chat.quick.blocked")}
                    </p>
                  )}
                </section>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  );
}

/** A-3: an ended call / idle chat. Nobody is there to read a message: phone the patient (the
 * registered number of a verified patient) or put the conversation on the callback queue. */
function EndedPanel({ view, busy, refused, callback, onCallback }: {
  view: StaffChatView;
  busy: boolean;
  refused: boolean;
  callback: "queued" | "already_queued" | null;
  onCallback: () => void;
}) {
  const { t } = useI18n();
  const phone = view.patient?.phone ?? null;
  const queued = callback !== null || !!view.in_callback_queue;
  return (
    <div className="stack" data-testid="conv-ended-panel">
      <AlertBanner kind="info" title={t("fd.chat.ended")}>
        {t(view.ended_reason === "call_ended" ? "fd.chat.endedCall" : view.ended_reason === "patient_ended" ? "fd.chat.endedPatient" : "fd.chat.endedIdle")}
      </AlertBanner>
      {refused && (
        <p className="field__error" role="alert" data-testid="conv-ended-refused">
          {t("fd.chat.endedRefused")}
        </p>
      )}
      <div className="row">
        {phone ? (
          <a className="btn btn--secondary" href={`tel:${phone}`} data-testid="conv-call-patient">
            {t("fd.chat.callPatient")} <bdi dir="ltr">{phone}</bdi>
          </a>
        ) : (
          <span className="muted" data-testid="conv-no-phone">{t("fd.chat.noPhone")}</span>
        )}
        <Button variant="secondary" loading={busy} disabled={queued} onClick={onCallback} data-testid="conv-add-callback">
          {t("fd.chat.addCallback")}
        </Button>
      </div>
      {queued && (
        <p role="status" data-testid="conv-callback-status">
          {t(callback === "queued" ? "fd.chat.callbackQueued" : "fd.chat.callbackAlready")}
        </p>
      )}
    </div>
  );
}

/** Staff-only drug-name check of a patient line (ADR 0029 §6, H08-C2/C5): corrections are
 * suggestions with the heard words shown; flags are "possible medicine" items to confirm. */
// C-f (ADR 0038 §5): which checks ran on a patient line and what each answered (staff only).
const CHECK_LABEL = {
  rules: "fd.checks.rules",
  classifier: "fd.checks.classifier",
  guard_b: "fd.checks.guard_b",
  models_skipped: "fd.checks.models_skipped",
} as const;
const INPUT_LABEL: Partial<Record<string, MessageKey>> = {
  redacted: "fd.checks.input.redacted",
  option_text: "fd.checks.input.option_text",
};
function ChecksNote({ checks }: { checks: MessageCheck[] }) {
  const { t } = useI18n();
  return (
    <p className="muted checks-note" data-testid="checks-note">
      {t("fd.checks.label")}:{" "}
      {checks.map((c, i) => {
        const inp = INPUT_LABEL[c.input];
        return (
          <span key={i}>
            {i > 0 && " · "}
            {t(CHECK_LABEL[c.kind])} <bdi dir="ltr">{c.outcome}</bdi>
            {inp && ` (${t(inp)})`}
          </span>
        );
      })}
    </p>
  );
}

function DrugNameNote({ dn }: { dn: DrugNames }) {
  const { t } = useI18n();
  if (dn.unavailable) {
    return <p className="muted drug-note" data-testid="drug-note">{t("fd.drug.unavailable")}</p>;
  }
  const corr = dn.corrections ?? [];
  const flags = dn.flags ?? [];
  if (corr.length === 0 && flags.length === 0) return null;
  return (
    <div className="drug-note" data-testid="drug-note">
      <p className="muted">{t("fd.drug.title")}</p>
      <ul>
        {corr.map((c, i) => (
          <li key={`c${i}`} dir="auto">{t("fd.drug.corrected", { name: c.name, heard: c.heard })}</li>
        ))}
        {flags.map((f, i) => (
          <li key={`f${i}`} dir="auto">{t("fd.drug.flag", { name: f.suggestion, heard: f.heard })}</li>
        ))}
      </ul>
    </div>
  );
}
