import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { AlertBanner } from "../../components/AlertBanner";
import { Button } from "../../components/Button";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { ClinicPhone } from "../../patient/ClinicPhone";
import { CallSession, TYPED_MAX, keypadDigit, type CallStatus, type Heard } from "../../patient/call/callClient";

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

  useEffect(() => () => session.current?.hangup(), []);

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

  return (
    <div className="stack">
      <h1>{t("page.call.title")}</h1>
      <p className="muted">{t("page.call.body")}</p>

      {emergency && (
        <div data-testid="call-emergency">
          <AlertBanner kind="warning" title={t("call.emergency.title")}>
            {t("call.emergency.body")}
          </AlertBanner>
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

      <section className="card stack" aria-labelledby="call-status-h">
        <h2 id="call-status-h">{t("call.status.title")}</h2>
        <p role="status" aria-live="polite" data-testid="call-status">
          {t(STATUS_KEY[status])}
          {inCall && ` — ${t(speaking ? "call.speaking" : "call.listening")}`}
        </p>
        {status === "consent" && <p data-testid="call-disclosure-full">{t("call.disclosure.full")}</p>}
        {/* not during the opening's first sentence or the emergency advice (a key never cuts them) */}
        {inCall && speaking && !emergency && (status !== "consent" || CONSENT_CUTTABLE.includes(playing)) && (
          <p className="note" data-testid="call-interrupt-hint">{t("call.interrupt.hint")}</p>
        )}
        <div className="row">
          {/* Separate keys: focus never carries from "Start call" onto "Hang up" (Space / Enter
              pressed after starting must not end the call). */}
          {!inCall ? (
            <Button key="start" patient onClick={() => void start()} data-testid="call-start">
              {t("call.start")}
            </Button>
          ) : (
            <Button key="hangup" patient variant="secondary" onClick={hangup} data-testid="call-hangup">
              {t("call.hangup")}
            </Button>
          )}
        </div>
      </section>

      {heardOn && (
        <section className="card stack" aria-labelledby="call-heard-h">
          <h2 id="call-heard-h">{t("call.heard.title")}</h2>
          <label className="row">
            <input type="checkbox" checked={showHeard} onChange={(e) => {
                setShowHeard(e.target.checked);
                e.target.blur(); // Space stops the assistant, not this box
              }} data-testid="call-heard-toggle" />
            {t("call.heard.toggle")}
          </label>
          <p className="muted">{t("call.heard.help")}</p>
          {showHeard && (
            <ol className="plain-list" data-testid="call-heard-list">
              {heard.map((h) => (
                <li key={h.n}>
                  <bdi dir="auto">{h.text}</bdi>
                  {!!h.unclear?.length && <span> ({t("call.heard.unclear")}: <bdi dir="ltr">{h.unclear.join(", ")}</bdi>)</span>}
                  {h.understood && <div className="muted">{t("call.heard.understood")}: <bdi dir="ltr">{Object.entries(h.understood).map(([k, v]) => `${k}=${v}`).join(", ")}</bdi></div>}
                </li>
              ))}
            </ol>
          )}
        </section>
      )}

      <section className="card stack" aria-labelledby="call-ptt-h">
        <h2 id="call-ptt-h">{t("call.ptt.title")}</h2>
        <label className="row">
          <input type="checkbox" checked={ptt} onChange={(e) => {
              togglePtt(e.target.checked);
              e.target.blur(); // Space is now push-to-talk, not this box
            }} data-testid="call-ptt-toggle" />
          {t("call.ptt.toggle")}
        </label>
        <p className="muted">{t("call.ptt.help")}</p>
        {ptt && (
          <Button
            patient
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
      </section>

      <section className="card stack" aria-labelledby="call-barge-h">
        <h2 id="call-barge-h">{t("call.barge.title")}</h2>
        <label className="row">
          <input type="checkbox" checked={speechBarge} onChange={(e) => {
              setSpeechBarge(e.target.checked);
              session.current?.setSpeechBarge(e.target.checked);
              e.target.blur(); // Space stops the assistant, not this box
            }} data-testid="call-barge-toggle" />
          {t("call.barge.toggle")}
        </label>
        <p className="muted">{t("call.barge.help")}</p>
      </section>

      <section className="card stack" aria-labelledby="call-keypad-h">
        <h2 id="call-keypad-h">{t("call.keypad.title")}</h2>
        <p className="muted">{t("call.keypad.help")} {t("call.keyboard.help")} {t("call.keyboard.interrupt")}</p>
        <div className="keypad" role="group" aria-label={t("call.keypad.title")}>
          {KEYS.map((k) => (
            <Button
              key={k}
              patient
              variant={k === "0" ? "primary" : "secondary"}
              disabled={!inCall}
              onClick={() => session.current?.key(k)}
              aria-label={k === "0" ? t("call.keypad.zero") : k === "*" ? t("call.keypad.star") : t("call.keypad.key", { n: k })}
            >
              <bdi dir="ltr">{k}</bdi>
            </Button>
          ))}
        </div>
        <div className="row">
          {/* U-2: the options are read once per call; this (or *, or saying "repeat") replays them */}
          <Button patient variant="secondary" disabled={!inCall} onClick={() => session.current?.key("*")} data-testid="call-repeat">
            {t("call.repeat")}
          </Button>
        </div>
        <p className="muted">{t("call.repeat.help")}</p>
        <div className="row">
          <Button patient variant="secondary" disabled={!inCall} onClick={() => session.current?.keypadMenu()} data-testid="call-keypad-menu">
            {t("call.keypadMenu")}
          </Button>
        </div>
        <p className="muted">{t("call.keypadMenu.help")}</p>
        <form
          className="row"
          onSubmit={(e) => {
            e.preventDefault();
            if (digits) session.current?.digits(digits);
            setDigits("");
          }}
        >
          <label htmlFor="call-digits">{t("call.digits.label")}</label>
          <input
            id="call-digits"
            data-testid="call-digits"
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
      </section>

      <section className="card stack" aria-labelledby="call-type-h">
        <h2 id="call-type-h">{t("call.type.title")}</h2>
        <p className="muted">{t("call.type.help")}</p>
        <form
          className="row"
          onSubmit={(e) => {
            e.preventDefault();
            if (session.current?.text(typed)) setSent((xs) => [...xs, typed.trim()].slice(-5));
            setTyped("");
          }}
        >
          <label htmlFor="call-type">{t("call.type.label")}</label>
          <input
            id="call-type"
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

      <section className="stack" aria-labelledby="call-other-h">
        <h2 id="call-other-h">{t("call.other.title")}</h2>
        <p>
          <ClinicPhone />
        </p>
        <p>
          <Link to="/book">{t("chat.link.book")}</Link>
        </p>
      </section>
    </div>
  );
}
