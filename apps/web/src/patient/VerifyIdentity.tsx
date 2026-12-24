import { useId, useRef, useState, type FormEvent } from "react";
import { verifyConfirm, verifyStart } from "../api/patient";
import { useI18n, type MessageKey } from "../i18n/I18nProvider";
import { AlertBanner } from "../components/AlertBanner";
import { Button } from "../components/Button";
import { TextInput } from "../components/Field";
import { ClinicPhone } from "./ClinicPhone";
import { usePatientSession } from "./PatientSession";

type Method = "mrn" | "phone";
type Notice = null | "sent" | "failed" | "locked" | "expired" | "badInput" | "network";

const NOTICE: Record<Exclude<Notice, null | "locked">, { kind: "info" | "warning"; title: MessageKey; body?: MessageKey }> = {
  sent: { kind: "info", title: "verify.sent.title", body: "verify.sent.body" },
  failed: { kind: "warning", title: "verify.failed.title", body: "verify.failed.body" },
  expired: { kind: "warning", title: "verify.expired.title", body: "verify.expired.body" },
  badInput: { kind: "warning", title: "verify.badInput.title", body: "verify.badInput.body" },
  network: { kind: "warning", title: "verify.network.title", body: "verify.network.body" },
};

// Identity verification before any appointment details (frontdesk-api.md): MRN or phone +
// date of birth → a one-time code to the REGISTERED phone → session token (sessionStorage).
// The start answer is the same whether or not the details matched, and so is our text.
export function VerifyIdentity({ onVerified, verificationId: started }: { onVerified?: () => void; verificationId?: string }) {
  const { t, lang } = useI18n();
  const session = usePatientSession();
  const [method, setMethod] = useState<Method>("mrn");
  const [ident, setIdent] = useState("");
  const [dob, setDob] = useState("");
  const [code, setCode] = useState("");
  // C-a (ADR 0038 §1): identity typed in the chat already started the verification: the code
  // stage at once (the code went to the registered phone, the same answer either way).
  const [stage, setStage] = useState<"start" | "code" | "failed">(started ? "code" : "start");
  const [verificationId, setVerificationId] = useState<string | null>(started ?? null);
  const [notice, setNotice] = useState<Notice>(started ? "sent" : null);
  const [errors, setErrors] = useState<{ ident?: string; dob?: string; code?: string }>({});
  const [busy, setBusy] = useState(false);
  const codeRef = useRef<HTMLDivElement>(null);
  const groupName = useId();

  async function start(e?: FormEvent, resend = false) {
    e?.preventDefault();
    const errs: typeof errors = {};
    if (!ident.trim()) errs.ident = t(method === "mrn" ? "verify.error.mrn" : "verify.error.phone");
    if (!dob) errs.dob = t("verify.error.dob");
    setErrors(errs);
    if (errs.ident || errs.dob) return;
    setBusy(true);
    setNotice(null);
    try {
      const who = method === "mrn" ? { mrn: ident.trim() } : { phone: ident.trim() };
      // A new code after a wrong one reuses the SAME verification id, so failures accumulate
      // on it (three → locked); the server invalidated the wrong code already.
      const body = { ...who, dob, language: lang, ...(resend && verificationId ? { verification_id: verificationId } : {}) };
      const r = await verifyStart(body);
      if (r.status === "challenge_issued") {
        setVerificationId(r.verification_id);
        setStage("code");
        setCode("");
        setNotice("sent");
        requestAnimationFrame(() => codeRef.current?.querySelector("input")?.focus());
      } else if (r.status === "locked") {
        setStage("start");
        setVerificationId(null);
        setNotice("locked");
      } else {
        setNotice("badInput");
      }
    } catch {
      setNotice("network");
    } finally {
      setBusy(false);
    }
  }

  async function confirm(e: FormEvent) {
    e.preventDefault();
    if (!/^\d{6}$/.test(code.trim())) {
      setErrors({ code: t("verify.error.code") });
      return;
    }
    setErrors({});
    if (!verificationId) return;
    setBusy(true);
    try {
      const r = await verifyConfirm({ verification_id: verificationId, code: code.trim() });
      if (r.status === "verified") {
        session.setToken(r.session_token);
        setNotice(null);
        onVerified?.();
      } else if (r.status === "failed") {
        // The wrong code is now invalid: offer "Send a new code" (same verification id).
        setCode("");
        setStage("failed");
        setNotice("failed");
      } else {
        // locked or expired: this verification is over; start again (or call the clinic).
        setStage("start");
        setVerificationId(null);
        setCode("");
        setNotice(r.status);
      }
    } catch {
      setNotice("network");
    } finally {
      setBusy(false);
    }
  }

  function restart() {
    setStage("start");
    setVerificationId(null);
    setCode("");
    setNotice(null);
  }

  return (
    <section className="card stack verify" aria-labelledby={`${groupName}-h`} data-testid="verify-identity">
      <h2 id={`${groupName}-h`}>{t("verify.title")}</h2>
      <p className="muted">{t("verify.intro")}</p>

      {notice === "locked" ? (
        <AlertBanner kind="warning" title={t("verify.locked.title")}>
          {t("verify.locked.body")} <ClinicPhone />
        </AlertBanner>
      ) : notice ? (
        <AlertBanner kind={NOTICE[notice].kind} title={t(NOTICE[notice].title)}>
          {NOTICE[notice].body ? t(NOTICE[notice].body!) : null}
        </AlertBanner>
      ) : null}

      {stage === "start" ? (
        <form className="stack" onSubmit={start} noValidate>
          <fieldset className="choice-group">
            <legend className="field__label">{t("verify.method")}</legend>
            {(["mrn", "phone"] as Method[]).map((m) => (
              <label key={m} className="choice">
                <input
                  type="radio"
                  name={groupName}
                  value={m}
                  checked={method === m}
                  onChange={() => {
                    setMethod(m);
                    setIdent("");
                    setErrors({});
                  }}
                />
                {t(m === "mrn" ? "verify.method.mrn" : "verify.method.phone")}
              </label>
            ))}
          </fieldset>
          {method === "mrn" ? (
            <TextInput label={t("verify.mrn")} hint={t("verify.mrn.hint")} value={ident} onChange={(e) => setIdent(e.target.value)} error={errors.ident} patient dir="ltr" autoComplete="off" />
          ) : (
            <TextInput label={t("verify.phone")} kind="phone" value={ident} onChange={(e) => setIdent(e.target.value)} error={errors.ident} patient dir="ltr" />
          )}
          <TextInput label={t("verify.dob")} kind="date" value={dob} onChange={(e) => setDob(e.target.value)} error={errors.dob} patient autoComplete="bday" />
          <Button type="submit" patient loading={busy}>
            {t("verify.sendCode")}
          </Button>
        </form>
      ) : stage === "failed" ? (
        <div className="row">
          <Button patient loading={busy} onClick={() => void start(undefined, true)}>
            {t("verify.resend")}
          </Button>
          <Button variant="secondary" patient onClick={restart}>
            {t("verify.restart")}
          </Button>
        </div>
      ) : (
        <form className="stack" onSubmit={confirm} noValidate>
          <div ref={codeRef}>
            <TextInput label={t("verify.code")} hint={t("verify.code.hint")} kind="otp" value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} error={errors.code} patient dir="ltr" />
          </div>
          <div className="row">
            <Button type="submit" patient loading={busy}>
              {t("verify.confirm")}
            </Button>
            <Button variant="secondary" patient onClick={restart}>
              {t("verify.restart")}
            </Button>
          </div>
        </form>
      )}
    </section>
  );
}
