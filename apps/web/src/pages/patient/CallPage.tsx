import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { AlertBanner } from "../../components/AlertBanner";
import { Button } from "../../components/Button";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { ClinicPhone } from "../../patient/ClinicPhone";
import { CallSession, type CallStatus } from "../../patient/call/callClient";

const KEYS = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "0"];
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
  const session = useRef<CallSession | null>(null);

  useEffect(() => () => session.current?.hangup(), []);

  const inCall = !["idle", "ended", "unavailable", "busy", "mic_denied"].includes(status);

  async function start() {
    setEmergency(false);
    setAiDown(false);
    const s = new CallSession({
      onStatus: setStatus,
      onSpeaking: setSpeaking,
      onEmergency: () => setEmergency(true),
      onAiUnavailable: () => setAiDown(true),
    });
    session.current = s;
    try {
      await s.start();
    } catch {
      setStatus("unavailable");
    }
  }

  function hangup() {
    session.current?.hangup();
    session.current = null;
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
        <div className="row">
          {!inCall ? (
            <Button patient onClick={() => void start()} data-testid="call-start">
              {t("call.start")}
            </Button>
          ) : (
            <Button patient variant="secondary" onClick={hangup} data-testid="call-hangup">
              {t("call.hangup")}
            </Button>
          )}
        </div>
      </section>

      <section className="card stack" aria-labelledby="call-keypad-h">
        <h2 id="call-keypad-h">{t("call.keypad.title")}</h2>
        <p className="muted">{t("call.keypad.help")}</p>
        <div className="keypad" role="group" aria-label={t("call.keypad.title")}>
          {KEYS.map((k) => (
            <Button
              key={k}
              patient
              variant={k === "0" ? "primary" : "secondary"}
              disabled={!inCall}
              onClick={() => session.current?.key(k)}
              aria-label={k === "0" ? t("call.keypad.zero") : t("call.keypad.key", { n: k })}
            >
              <bdi dir="ltr">{k}</bdi>
            </Button>
          ))}
        </div>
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
