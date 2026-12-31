import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { ApiError } from "../api/http";
import { chatBook, chatVerified, endChat, getChat, getChatStatus, sayChat, startChat } from "../api/chat";
import type { ChatAppointment, ChatMessage, ChatSlot, ChatUi } from "../api/types";
import { fmtDateTime } from "../format";
import { useI18n, type MessageKey } from "../i18n/I18nProvider";
import { AlertBanner } from "../components/AlertBanner";
import { EmergencyMessage } from "../components/alerts/RedFlagBanner";
import { Button } from "../components/Button";
import { Icon } from "../components/Icon";
import { ChatBubble, ChatLog } from "../components/ChatBubble";
import { TextInput } from "../components/Field";
import { ClinicPhone } from "./ClinicPhone";
import { isSessionEnded, patientErrorKey } from "./errors";
import { PATIENT_TOKEN_KEY, usePatientSession } from "./PatientSession";
import { VerifyIdentity } from "./VerifyIdentity";

// Patient AI chat (ADR 0023). The client shows what the server sent: every assistant message is
// an approved template that passed the outbound gate. Choices (slots, verify, links) come from
// the turn's `ui` field and act through the same non-AI scheduling engine as web booking.
export const CHAT_TOKEN_KEY = "clinic.chat.token.v1";
export const STAFF_WORD = "staff"; // handled in code by the turn engine (no model call)

function readChatToken(): string | null {
  try {
    return window.sessionStorage.getItem(CHAT_TOKEN_KEY);
  } catch {
    return null;
  }
}
function writeChatToken(t: string | null): void {
  try {
    if (t) window.sessionStorage.setItem(CHAT_TOKEN_KEY, t);
    else window.sessionStorage.removeItem(CHAT_TOKEN_KEY);
  } catch {
    /* the chat lasts for this page only */
  }
}

function AppointmentLabel({ a, n }: { a: ChatAppointment; n?: number }) {
  const { lang } = useI18n();
  return (
    <>
      {n !== undefined && (
        <>
          <span className="slot-num" aria-hidden="true">{n}.</span>{" "}
        </>
      )}
      <bdi>{fmtDateTime(a.starts_at, lang)}</bdi> · <span dir="auto">{a.provider_name}</span>
    </>
  );
}

export function ChatPanel() {
  const { t, lang } = useI18n();
  const session = usePatientSession();
  const [chatToken, setChatToken] = useState<string | null>(() => readChatToken());
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [mode, setMode] = useState<"ai" | "human">("ai");
  const [ui, setUi] = useState<ChatUi>(null);
  const [pendingSlot, setPendingSlot] = useState<ChatSlot | null>(null);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [replying, setReplying] = useState(false); // a message was sent, the answer is on its way
  const [error, setError] = useState<MessageKey | null>(null);
  const [limited, setLimited] = useState(false);
  // A-10: "End chat" (asked once to confirm) -> the chat is ended for staff too; "Start a new
  // chat" opens a NEW conversation. The verified web session is kept as it is (identity is asked
  // again only where it always is: booking, appointments).
  const [ended, setEnded] = useState(false);
  const [confirmEnd, setConfirmEnd] = useState(false);
  const inputRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    getChatStatus().then(
      (s) => setLimited(s.assistant !== "available"),
      () => setLimited(true),
    );
  }, []);

  const open = useCallback(async () => {
    setError(null);
    try {
      const stored = readChatToken();
      if (stored) {
        try {
          const v = await getChat(stored);
          setMessages(v.messages);
          setMode(v.mode);
          setEnded(!!v.ended_by_patient);
          return;
        } catch {
          writeChatToken(null);
        }
      }
      const v = await startChat(lang);
      writeChatToken(v.token);
      setChatToken(v.token);
      setMessages(v.messages);
      setMode(v.mode);
      setEnded(false);
    } catch (err) {
      setError(patientErrorKey(err));
    }
    // the language only matters when a conversation starts
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  async function end() {
    if (!chatToken || busy) return;
    setBusy(true);
    setError(null);
    try {
      const v = await endChat(chatToken);
      setMessages(v.messages);
      setEnded(true);
      setUi(null);
      setPendingSlot(null);
      setConfirmEnd(false);
    } catch (err) {
      setError(patientErrorKey(err));
    } finally {
      setBusy(false);
    }
  }

  async function startNew() {
    writeChatToken(null);
    setChatToken(null);
    setMessages([]);
    setUi(null);
    setText("");
    await open();
  }

  useEffect(() => {
    void open();
  }, [open]);

  // Staff can join, write and hand back without a patient turn: poll gently (faster while staff
  // hold the chat).
  useEffect(() => {
    if (!chatToken || ended) return;
    const h = window.setInterval(() => {
      getChat(chatToken).then((v) => {
        setMessages(v.messages);
        setMode(v.mode);
      }, () => undefined);
    }, mode === "human" ? 3000 : 6000);
    return () => window.clearInterval(h);
  }, [chatToken, mode, ended]);

  async function say(body: string) {
    if (!chatToken || !body.trim() || busy) return;
    setBusy(true);
    setReplying(true);
    setError(null);
    try {
      const r = await sayChat(chatToken, body.trim(), session.token);
      setMessages(r.messages);
      setMode(r.mode);
      setUi(r.ui);
      setText("");
    } catch (err) {
      setError(patientErrorKey(err));
    } finally {
      setBusy(false);
      setReplying(false);
      inputRef.current?.querySelector("input")?.focus();
    }
  }

  async function bookSlot(slot: ChatSlot, freshToken?: string) {
    const ptok = freshToken ?? session.token;
    if (!chatToken) return;
    if (!ptok) {
      setPendingSlot(slot);
      setUi({ kind: "verify" });
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const r = await chatBook(chatToken, ptok, slot.slot_id, slot.reschedule_of);
      setMessages(r.messages);
      // E-z: after a same-day booking the nurse's intake questions may follow (option buttons)
      setUi(r.ui ?? null);
      setPendingSlot(null);
    } catch (err) {
      if (isSessionEnded(err)) {
        session.clear();
        setPendingSlot(slot);
        setUi({ kind: "verify" });
      } else setError(patientErrorKey(err));
    } finally {
      setBusy(false);
    }
  }

  async function onVerified() {
    if (!chatToken) return;
    const tok = readPatientToken();
    if (!tok) return;
    try {
      const v = await chatVerified(chatToken, tok);
      setMessages(v.messages);
      if (pendingSlot) await bookSlot(pendingSlot, tok);
      else setUi(null);
    } catch (err) {
      setError(err instanceof ApiError && err.status === 403 ? "chat.error.otherPatient" : patientErrorKey(err));
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    void say(text);
  }

  return (
    <div className="stack chat-page">
      {limited && (
        <div data-testid="chat-degraded">
          <AlertBanner kind="degraded" title={t("chat.degraded.title")}>
            {t("chat.degraded.body")} <ClinicPhone />
          </AlertBanner>
        </div>
      )}
      <section className="card chat-card" aria-label={t("page.patient.chat.history")}>
        <ChatLog label={t("page.patient.chat.history")}>
          {messages.map((m) =>
            m.template_key === "safety.emergency_advice" ? (
              <EmergencyMessage key={m.id} text={m.text} meta={<>{t("chat.assistant")} · <time><bdi>{fmtDateTime(m.created_at, lang)}</bdi></time></>} />
            ) : (
              <ChatBubble key={m.id} author={m.role} text={m.text} time={fmtDateTime(m.created_at, lang)} staffName={m.author ?? ""} />
            ),
          )}
        </ChatLog>
        {/* Not while staff hold the chat: nobody is typing just because a message was sent. */}
        {replying && mode === "ai" && (
          <p className="typing" role="status" data-testid="chat-replying">
            <span className="typing__dots" aria-hidden="true"><i /><i /><i /></span>
            {t("chat.replying")}
          </p>
        )}
      </section>

      {ui?.kind === "slots" && (
        <section className="card stack quick" aria-labelledby="chat-slots-h" data-testid="chat-slots">
          <h2 id="chat-slots-h">{t("chat.slots.title")}</h2>
          <ul className="slot-list">
            {ui.slots.map((s, i) => (
              <li key={s.slot_id}>
                <Button variant="secondary" patient disabled={busy} onClick={() => void bookSlot(s)}>
                  <span className="slot-num" aria-hidden="true">{i + 1}.</span> <bdi>{fmtDateTime(s.starts_at, lang)}</bdi> · <span dir="auto">{s.provider_name}</span>
                </Button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {ui?.kind === "appointments" && ui.appointments && ui.appointments.length > 0 && (
        <section className="card stack quick" aria-labelledby="chat-appts-h" data-testid="chat-appointments">
          <h2 id="chat-appts-h">{t("chat.appointments.title")}</h2>
          {/* U-1: each button sends its number, a constrained reply (ADR 0024 §2); the server
              maps it to the appointment it listed. */}
          <ul className="slot-list">
            {ui.appointments.map((a, i) => (
              <li key={a.appointment_id}>
                <Button variant="secondary" patient disabled={busy} onClick={() => void say(String(i + 1))}>
                  <AppointmentLabel a={a} n={i + 1} />
                </Button>
              </li>
            ))}
          </ul>
          {ui.more && (
            <div className="row">
              <Button variant="secondary" patient disabled={busy} onClick={() => void say("next")} data-testid="chat-appointments-more">
                {t("chat.appointments.more")}
              </Button>
            </div>
          )}
        </section>
      )}
      {ui?.kind === "doctor_confirm" && (
        <section className="card stack quick" aria-labelledby="chat-doctor-h" data-testid="chat-doctor-confirm">
          <h2 id="chat-doctor-h" dir="auto">{ui.doctor}</h2>
          <div className="row">
            <Button variant="secondary" patient disabled={busy} onClick={() => void say("1")}>{t("chat.doctor.yes")}</Button>
            <Button variant="secondary" patient disabled={busy} onClick={() => void say("2")}>{t("chat.doctor.no")}</Button>
          </div>
        </section>
      )}
      {ui?.kind === "options" && (
        <section className="card stack quick" aria-labelledby="chat-options-h" data-testid="chat-options">
          <h2 id="chat-options-h">{t("chat.options.title")}</h2>
          {ui.appointment && (
            <p className="note" data-testid="chat-chosen-appointment">
              <AppointmentLabel a={ui.appointment} />
            </p>
          )}
          {/* Number buttons send exactly the offered number: a constrained reply (ADR 0024 §2). */}
          <ul className="slot-list option-list">
            {ui.options.map((n) => (
              <li key={n}>
                <Button variant="secondary" patient disabled={busy} aria-label={t("chat.options.option", { n })} onClick={() => void say(n)}>
                  {n}
                </Button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {ui?.kind === "verify" && !session.token && (
        <section className="stack chat-verify" aria-labelledby="chat-verify-h" data-testid="chat-verify">
          <h2 id="chat-verify-h">{t("chat.verify.title")}</h2>
          <VerifyIdentity key={ui.verification_id ?? "form"} verificationId={ui.verification_id} onVerified={() => void onVerified()} />
        </section>
      )}
      {((ui?.kind === "appointments" && !ui.appointments?.length) || (ui?.kind === "verify" && session.token)) && (
        <p>
          <Link to="/book/appointments">{t("chat.link.appointments")}</Link>
        </p>
      )}
      {ui?.kind === "booking_link" && (
        <p>
          <Link to="/book">{t("chat.link.book")}</Link> · <Link to="/book/waitlist">{t("chat.link.waitlist")}</Link>
        </p>
      )}

      {error && (
        <p className="field__error" role="alert">
          <span aria-hidden="true">⚠</span> {t(error)}
        </p>
      )}
      {/* D-a: a persistent status (not only the one-off "staff joined" message) for as long as
          staff hold the conversation, next to the input so it stays in view; it goes away after
          the hand-back. The mode comes from the server on every poll and turn. */}
      {mode === "human" && (
        <p className="note chat-status" role="status" data-testid="chat-human">
          {t("chat.humanMode")}
        </p>
      )}
      {ended ? (
        <section className="card stack" aria-labelledby="chat-ended-h" data-testid="chat-ended">
          <h2 id="chat-ended-h">{t("chat.end")}</h2>
          <p role="status">
            {t("chat.ended")} <ClinicPhone />
          </p>
          <div className="row">
            <Button patient onClick={() => void startNew()} data-testid="chat-new">
              {t("chat.new")}
            </Button>
          </div>
        </section>
      ) : (
        <>
      <form className="row chat-form" onSubmit={submit} noValidate>
        <div ref={inputRef} className="chat-form__input">
          <TextInput label={t("page.patient.chat.input")} value={text} maxLength={1000} onChange={(e) => setText(e.target.value)} patient autoComplete="off" />
        </div>
        <Button icon={<Icon name="send" mirror />} type="submit" patient loading={busy} disabled={!chatToken}>
          {t("page.patient.chat.send")}
        </Button>
        <Button variant="secondary" patient disabled={busy || !chatToken} onClick={() => void say(STAFF_WORD)}>
          {t("chat.person")}
        </Button>
      </form>
      {confirmEnd ? (
        <div className="row" role="group" aria-label={t("chat.end.confirm")} data-testid="chat-end-confirm">
          <span>{t("chat.end.confirm")}</span>
          <Button variant="secondary" patient loading={busy} onClick={() => void end()} data-testid="chat-end-yes">
            {t("chat.end.yes")}
          </Button>
          <Button variant="secondary" patient disabled={busy} onClick={() => setConfirmEnd(false)}>
            {t("chat.end.no")}
          </Button>
        </div>
      ) : (
        <div className="row">
          <Button variant="secondary" patient disabled={busy || !chatToken} onClick={() => setConfirmEnd(true)} data-testid="chat-end">
            {t("chat.end")}
          </Button>
        </div>
      )}
        </>
      )}
    </div>
  );
}

function readPatientToken(): string | null {
  try {
    return window.sessionStorage.getItem(PATIENT_TOKEN_KEY);
  } catch {
    return null;
  }
}
