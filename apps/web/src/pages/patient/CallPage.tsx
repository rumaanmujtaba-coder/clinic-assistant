import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { AlertBanner } from "../../components/AlertBanner";
import { PatientEmergencyNotice } from "../../components/alerts/RedFlagBanner";
import { Button } from "../../components/Button";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { ClinicPhone } from "../../patient/ClinicPhone";
import { CallSession, TYPED_MAX, keypadDigit, type CallStatus, type Heard } from "../../patient/call/callClient";
import { VoiceOrb, orbState } from "../../patient/call/VoiceOrb";
import "./call.css";

const KEYS = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "*", "0"];
/** After the opening's first sentence (never cut), a key stops the assistant (ADR 0041). */
const CONSENT_CUTTABLE = ["voice.consent_question", "voice.consent_reask"];
const HEARD_MAX = 20;
const STATUS_KEY: Record<CallStatus, MessageKey> = {
  idle: "call.status.idle",
  connecting: "call.status.connecting",
  consent: "call.status.consent",
  active: "call.status.active",
  transferred: "call.status.transferred",
  declined: "call.status.declined",
  keypad: "call.status.keypad",
  staff: "call.status.staff",
  ended: "call.status.ended",
  unavailable: "call.status.unavailable",
  busy: "call.status.busy",
  mic_denied: "call.status.mic_denied",
};

// Browser "phone" (Phase 7 part 2, ADR 0026). Everything the caller hears is approved template
// audio that passed the outbound gate on the server; the page itself shows only fixed labels.
// The non-AI front-desk paths (phone, web booking) are always on the page (rule 1).
export function CallPage() {
  const { t } = useI18n();
  const [status, setStatus] = useState<CallStatus>("idle");
  const [speaking, setSpeaking] = useState(false);
  const [emergency, setEmergency] = useState(false);
  const [aiDown, setAiDown] = useState(false);
  const [digits, setDigits] = useState("");
  const [ptt, setPtt] = useState(false); // push-to-talk (ADR 0036); hands-free is the default
  const [speechBarge, setSpeechBarge] = useState(false); // ADR 0040: interruption by key is the default
  const [held, setHeld] = useState(false);
  const [typed, setTyped] = useState("");
  const [sent, setSent] = useState<string[]>([]);
  const [playing, setPlaying] = useState(""); // template key now playing
  const [heardOn, setHeardOn] = useState(false); // the server offers it (test service only)
  const [showHeard, setShowHeard] = useState(true);
  const [heard, setHeard] = useState<Heard[]>([]);
  const session = useRef<CallSession | null>(null);
  const heardBox = useRef<HTMLDivElement | null>(null);

  useEffect(() => () => session.current?.hangup(), []);

  // The newest turn is the one to read: keep it in view inside the panel (never the page).
  useEffect(() => {
    if (heardBox.current) heardBox.current.scrollTop = heardBox.current.scrollHeight;
  }, [heard, showHeard]);

  const inCall = !["idle", "ended", "unavailable", "busy", "mic_denied"].includes(status);

  function press() {
    session.current?.pttDown();
    setHeld(true);
  }
  function release() {
    session.current?.pttUp();
    setHeld(false);
  }

  // Keyboard (R-1, ADR 0036): 0-9 are keypad presses in every call state; Space is push-to-talk
  // when that mode is on. Not while typing in a field (the digit and "Type instead" boxes).
  useEffect(() => {
    if (!inCall) return;
    const typing = (el: EventTarget | null) =>
      el instanceof HTMLElement && (el.isContentEditable || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || (el.tagName === "INPUT" && !["checkbox", "radio", "button", "submit"].includes((el as HTMLInputElement).type)));
    const down = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || typing(e.target)) return;
      const d = keypadDigit(e.key);
      if (d !== null) {
        e.preventDefault();
        if (!e.repeat) session.current?.key(d);
        return;
      }
      if (ptt && e.code === "Space") {
        e.preventDefault();
        if (!e.repeat) press();
        return;
      }
      // U-4: any other key (Space included) stops the assistant speaking; the server keeps a
      // protected message (emergency advice) playing. Tab / Shift stay keyboard navigation.
      if (!e.repeat && !["Tab", "Shift", "CapsLock", "Escape"].includes(e.key)) {
        if (e.code === "Space") e.preventDefault();
        session.current?.interrupt(e.code === "Space" ? "space" : "keyboard");
      }
    };
    const up = (e: KeyboardEvent) => {
      if (ptt && e.code === "Space" && !typing(e.target)) {
        e.preventDefault();
        release();
      }
    };
    const blur = () => release(); // never a stuck hold
    document.addEventListener("keydown", down);
    document.addEventListener("keyup", up);
    window.addEventListener("blur", blur);
    return () => {
      document.removeEventListener("keydown", down);
      document.removeEventListener("keyup", up);
      window.removeEventListener("blur", blur);
    };
  }, [inCall, ptt]);

  async function start() {
    setEmergency(false);
    setAiDown(false);
    setSent([]);
    setHeard([]);
    setHeardOn(false);
    setPlaying("");
    const s = new CallSession({
      onStatus: setStatus,
      onSpeaking: setSpeaking,
      onEmergency: () => setEmergency(true),
      onAiUnavailable: () => setAiDown(true),
      onTemplate: setPlaying,
      onHeardAvailable: () => setHeardOn(true),
      onHeard: (h) =>
        setHeard((xs) => {
          const old = xs.find((x) => x.n === h.n);
          if (!old) return [...xs, h].slice(-HEARD_MAX);
          return xs.map((x) => (x.n === h.n ? { ...x, understood: h.understood ?? x.understood } : x));
        }),
    });
    session.current = s;
    if (ptt) s.setPushToTalk(true);
    if (speechBarge) s.setSpeechBarge(true);
    try {
      await s.start(); // sends both choices once connected
    } catch {
      setStatus("unavailable");
    }
  }

  function hangup() {
    session.current?.hangup();
    session.current = null;
    setHeld(false);
  }

  function togglePtt(on: boolean) {
    setPtt(on);
    setHeld(false);
    session.current?.setPushToTalk(on);
  }

  // The large line says what is happening now; the small one says where the call is.
  const orb = orbState(status, speaking);
  const doing: MessageKey | null = orb === "speaking" ? "call.speaking" : orb === "listening" ? "call.listening" : null;
  // not during the opening's first sentence or the emergency advice (a key never cuts them)
  const canInterrupt = inCall && speaking && !emergency && (status !== "consent" || CONSENT_CUTTABLE.includes(playing));

  return (
    <div className="call">
      <header>
        <h1>{t("page.call.title")}</h1>
        <p className="muted call__intro">{t("page.call.body")}</p>
      </header>

      {emergency && (
        <div data-testid="call-emergency">
          <PatientEmergencyNotice title={t("call.emergency.title")}>{t("call.emergency.body")}</PatientEmergencyNotice>
        </div>
      )}
      {(aiDown || status === "unavailable" || status === "busy" || status === "mic_denied") && (
        <div data-testid="call-fallback">
          <AlertBanner
            kind="degraded"
            title={t(status === "mic_denied" ? "call.fallback.mic" : status === "busy" ? "call.fallback.busy" : "call.fallback.down")}
          >
            {t("call.fallback.body")} <ClinicPhone />
          </AlertBanner>
        </div>
      )}

      <section className="card call-stage" data-quiet={emergency || undefined} aria-labelledby="call-status-h">
        <h2 id="call-status-h" className="visually-hidden">{t("call.status.title")}</h2>
        <VoiceOrb state={orb} quiet={emergency} />
        <p className="call-stage__status" role="status" aria-live="polite" data-testid="call-status">
          <span className="call-stage__now">{t(doing ?? STATUS_KEY[status])}</span>{" "}
          {doing && <span className="call-stage__where">{t(STATUS_KEY[status])}</span>}
        </p>
        {status === "consent" && <p className="call-stage__disclosure" data-testid="call-disclosure-full">{t("call.disclosure.full")}</p>}
        <div className="call-stage__hint">
          {canInterrupt && (
            <p className="call-hint" data-testid="call-interrupt-hint">
              <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
                <path d="M3 7h18v10H3zM7 11h.01M12 11h.01M17 11h.01M8 14h8" />
              </svg>
              {t("call.interrupt.hint")}
            </p>
          )}
        </div>
        {/* Separate keys: focus never carries from "Start call" onto "Hang up" (Space / Enter
            pressed after starting must not end the call). */}
        {!inCall ? (
          <Button key="start" patient className="call-stage__main" onClick={() => void start()} data-testid="call-start">
            {t("call.start")}
          </Button>
        ) : (
          <Button key="hangup" patient variant="secondary" className="call-stage__main" onClick={hangup} data-testid="call-hangup">
            {t("call.hangup")}
          </Button>
        )}
      </section>

      <section className="card call-pad" aria-labelledby="call-keypad-h">
        <h2 id="call-keypad-h">{t("call.keypad.title")}</h2>
        {/* A phone keypad is never mirrored: 1-2-3 runs left to right in Urdu too. */}
        <div className="keypad call-pad__keys" dir="ltr" role="group" aria-label={t("call.keypad.title")}>
          {KEYS.map((k) => (
            <Button
              key={k}
              patient
              className="call-key"
              variant={k === "0" ? "primary" : "secondary"}
              disabled={!inCall}
              onClick={() => session.current?.key(k)}
              aria-label={k === "0" ? t("call.keypad.zero") : k === "*" ? t("call.keypad.star") : t("call.keypad.key", { n: k })}
            >
              <bdi dir="ltr">{k}</bdi>
            </Button>
          ))}
        </div>
        <div className="call-pad__side">
          <p className="call-pad__help">{t("call.keypad.help")}</p>
          <div className="call-action">
            {/* U-2: the options are read once per call; this (or *, or saying "repeat") replays them */}
            <Button patient variant="secondary" disabled={!inCall} onClick={() => session.current?.key("*")} data-testid="call-repeat">
              {t("call.repeat")}
            </Button>
            <p className="muted">{t("call.repeat.help")}</p>
          </div>
          <div className="call-action">
            <Button patient variant="secondary" disabled={!inCall} onClick={() => session.current?.keypadMenu()} data-testid="call-keypad-menu">
              {t("call.keypadMenu")}
            </Button>
            <p className="muted">{t("call.keypadMenu.help")}</p>
          </div>
        </div>
        <form
          className="call-form call-pad__digits"
          onSubmit={(e) => {
            e.preventDefault();
            if (digits) session.current?.digits(digits);
            setDigits("");
          }}
        >
          <label htmlFor="call-digits">{t("call.digits.label")}</label>
          <input
            id="call-digits"
            className="input input--patient"
            data-testid="call-digits"
            dir="ltr"
            inputMode="numeric"
            autoComplete="off"
            pattern="[0-9]*"
            maxLength={15}
            disabled={!inCall}
            value={digits}
            onChange={(e) => setDigits(e.target.value.replace(/[^0-9]/g, ""))}
          />
          <Button patient type="submit" variant="secondary" disabled={!inCall || !digits} data-testid="call-digits-send">
            {t("call.digits.send")}
          </Button>
        </form>
        <p className="muted call-pad__digits">{t("call.keyboard.help")} {t("call.keyboard.interrupt")}</p>
      </section>

      <div className="call-secondary">
        <section className="card stack" aria-labelledby="call-ptt-h">
          <h2 id="call-ptt-h">{t("call.ptt.title")}</h2>
          <label className="switch-row">
            <input type="checkbox" className="switch" checked={ptt} onChange={(e) => {
                togglePtt(e.target.checked);
                e.target.blur(); // Space is now push-to-talk, not this box
              }} data-testid="call-ptt-toggle" />
            <span>{t("call.ptt.toggle")}</span>
          </label>
          {ptt && (
            <Button
              patient
              className="call-hold"
              variant={held ? "primary" : "secondary"}
              disabled={!inCall}
              aria-pressed={held}
              data-testid="call-ptt-hold"
              onPointerDown={(e) => {
                e.currentTarget.setPointerCapture?.(e.pointerId);
                press();
              }}
              onPointerUp={release}
              onPointerCancel={release}
              onLostPointerCapture={release}
            >
              {t(held ? "call.ptt.holding" : "call.ptt.hold")}
            </Button>
          )}
          <p className="muted">{t("call.ptt.help")}</p>
        </section>

        <section className="card stack" aria-labelledby="call-type-h">
          <h2 id="call-type-h">{t("call.type.title")}</h2>
          <form
            className="call-form"
            onSubmit={(e) => {
              e.preventDefault();
              if (session.current?.text(typed)) setSent((xs) => [...xs, typed.trim()].slice(-5));
              setTyped("");
            }}
          >
            <label htmlFor="call-type">{t("call.type.label")}</label>
            <input
              id="call-type"
              className="input input--patient"
              data-testid="call-type"
              dir="auto"
              autoComplete="off"
              maxLength={TYPED_MAX}
              disabled={!inCall}
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
            />
            <Button patient type="submit" variant="secondary" disabled={!inCall || !typed.trim()} data-testid="call-type-send">
              {t("call.type.send")}
            </Button>
          </form>
          <p className="muted">{t("call.type.help")}</p>
          {sent.length > 0 && (
            <div>
              <h3>{t("call.type.sent")}</h3>
              <ul className="plain-list" data-testid="call-typed-list">
                {sent.map((x, i) => (
                  <li key={i}>
                    <bdi dir="auto">{x}</bdi>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>
      </div>

      <section className="card stack" aria-labelledby="call-barge-h">
        <h2 id="call-barge-h">{t("call.barge.title")}</h2>
        <label className="switch-row">
          <input type="checkbox" className="switch" checked={speechBarge} onChange={(e) => {
              setSpeechBarge(e.target.checked);
              session.current?.setSpeechBarge(e.target.checked);
              e.target.blur(); // Space stops the assistant, not this box
            }} data-testid="call-barge-toggle" />
          <span>{t("call.barge.toggle")}</span>
        </label>
        <p className="muted">{t("call.barge.help")}</p>
      </section>

      <section className="call-other" aria-labelledby="call-other-h">
        <h2 id="call-other-h">{t("call.other.title")}</h2>
        <p>
          <ClinicPhone />
        </p>
        <p>
          <Link to="/book">{t("chat.link.book")}</Link>
        </p>
      </section>

      {/* A panel beside the page on wide screens, a drawer at the bottom on narrow ones. */}
      {heardOn && (
        <section className="call-heard" aria-labelledby="call-heard-h">
          <h2 id="call-heard-h">{t("call.heard.title")}</h2>
          <label className="switch-row">
            <input type="checkbox" className="switch" checked={showHeard} onChange={(e) => {
                setShowHeard(e.target.checked);
                e.target.blur(); // Space stops the assistant, not this box
              }} data-testid="call-heard-toggle" />
            <span>{t("call.heard.toggle")}</span>
          </label>
          {showHeard && (
            <div className="call-heard__scroll" ref={heardBox} role="group" aria-labelledby="call-heard-h" tabIndex={0}>
              <p className="muted">{t("call.heard.help")}</p>
              <ol className="plain-list" data-testid="call-heard-list">
                {heard.map((h) => (
                  <li key={h.n} className={h.unclear?.length ? "call-turn call-turn--unclear" : "call-turn"}>
                    <bdi dir="auto">{h.text}</bdi>
                    {!!h.unclear?.length && <span> ({t("call.heard.unclear")}: <bdi dir="ltr">{h.unclear.join(", ")}</bdi>)</span>}
                    {h.understood && <div className="muted">{t("call.heard.understood")}: <bdi dir="ltr">{Object.entries(h.understood).map(([k, v]) => `${k}=${v}`).join(", ")}</bdi></div>}
                  </li>
                ))}
              </ol>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
