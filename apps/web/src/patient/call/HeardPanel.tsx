import { useId } from "react";
import { fmtDay, textLang } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import type { Heard } from "./callClient";
import "./heard.css";

/** Why the server did not use a turn (services/voice/audio_config.py, orchestrator.py). */
const WHY: Record<string, MessageKey> = {
  over_protected_audio: "call.why.over_protected_audio",
  low_confidence: "call.why.low_confidence",
  barge_grace: "call.why.barge_grace",
  spoken_over: "call.why.spoken_over",
  empty: "call.why.empty",
  no_speech: "call.why.no_speech",
  short_fragment: "call.why.short_fragment",
  too_short: "call.why.too_short",
  too_quiet: "call.why.too_quiet",
  repetitive: "call.why.repetitive",
  hallucination: "call.why.hallucination",
  asr_flag: "call.why.asr_flag",
};

/** Understood intents and actions (services/chat/nlu.py, services/voice/brain.py) in plain words. */
const MEANT: Record<string, MessageKey> = {
  book_appointment: "call.meant.book_appointment",
  reschedule_appointment: "call.meant.reschedule_appointment",
  cancel_appointment: "call.meant.cancel_appointment",
  list_appointments: "call.meant.list_appointments",
  verify_identity: "call.meant.verify_identity",
  choose_option: "call.meant.choose_option",
  confirm: "call.meant.confirm",
  deny: "call.meant.deny",
  consent_yes: "call.meant.consent_yes",
  consent_no: "call.meant.consent_no",
  faq_hours: "call.meant.faq_hours",
  faq_services: "call.meant.faq_services",
  faq_preparation: "call.meant.faq_preparation",
  faq_location: "call.meant.faq_location",
  faq_fees: "call.meant.faq_fees",
  request_human: "call.meant.request_human",
  human: "call.meant.request_human",
  repeat: "call.meant.repeat",
  menu_repeat: "call.meant.repeat",
  report_symptoms: "call.meant.health",
  medication_question: "call.meant.health",
  medication_refill_request: "call.meant.health",
  lab_result_query: "call.meant.health",
  goodbye: "call.meant.goodbye",
  out_of_scope: "call.meant.out_of_scope",
  abusive: "call.meant.abusive",
};
const SPECIALTY: Record<string, MessageKey> = {
  general_practice: "specialty.general_practice",
  internal_medicine: "specialty.internal_medicine",
  paediatrics: "specialty.paediatrics",
  gynaecology: "specialty.gynaecology",
  cardiology: "specialty.cardiology",
  dermatology: "specialty.dermatology",
  ent: "specialty.ent",
  orthopaedics: "specialty.orthopaedics",
  psychiatry: "specialty.psychiatry",
  endocrinology: "specialty.endocrinology",
  ophthalmology: "specialty.ophthalmology",
};

export type TurnUse = "used" | "ignored" | "notUnderstood" | "clear";

/** "Used" only when the server said what it understood; a clear turn without that is "clear". */
export function turnUse(h: Heard): TurnUse {
  if (h.unclear?.length) return "ignored";
  if (!h.understood) return "clear";
  if (["not_understood", "reask"].includes(h.understood.action)) return "notUnderstood";
  return "used";
}

export function meantKey(u: Record<string, string>): MessageKey {
  if (u.action?.startsWith("escalated")) return "call.meant.safety";
  return MEANT[u.intent] ?? MEANT[u.action] ?? "call.meant.answer";
}

const USE: Record<TurnUse, { icon: string; label: MessageKey }> = {
  used: { icon: "✓", label: "call.heard.used" },
  ignored: { icon: "⊘", label: "call.heard.ignored" },
  notUnderstood: { icon: "?", label: "call.heard.notUnderstood" },
  clear: { icon: "•", label: "call.heard.clear" },
};

/** The raw code, shown on hover, focus or tap. */
function CodeTip({ code }: { code: string }) {
  const { t } = useI18n();
  const id = useId();
  return (
    <span className="code-tip">
      <button type="button" className="code-tip__btn" aria-label={t("call.heard.code")} aria-describedby={id}>
        <span aria-hidden="true">ⓘ</span>
      </button>
      <code id={id} role="tooltip" dir="ltr" className="code-tip__text">{code}</code>
    </span>
  );
}

function Turn({ h }: { h: Heard }) {
  const { t, lang } = useI18n();
  const use = turnUse(h);
  const u = h.understood;
  const identity = h.text === "[identity answer]"; // the server never sends those words
  const text = identity ? t("call.heard.identity") : (h.text ?? "");
  const details = u && [u.specialty && (SPECIALTY[u.specialty] ? t(SPECIALTY[u.specialty]) : null), u.date && fmtDay(String(u.date), lang), u.time].filter(Boolean);
  const code = use === "ignored" ? h.unclear!.join(", ") : u ? Object.entries(u).map(([k, v]) => `${k}=${v}`).join(", ") : "";
  return (
    <li className={`turn turn--${use}`} data-use={use}>
      <p className="turn__head">
        <span className="turn__use"><span aria-hidden="true">{USE[use].icon}</span> {t(USE[use].label)}</span>
        {code && <CodeTip code={code} />}
      </p>
      <p className="turn__text" dir="auto" lang={identity ? lang : textLang(text)}>{text}</p>
      {use === "ignored" &&
        [...new Set(h.unclear!.map((r) => WHY[r] ?? "call.why.other"))].map((k) => <p key={k} className="turn__why">{t(k)}</p>)}
      {use === "used" && u && (
        <p className="turn__meant">
          {t("call.heard.understood")}: <strong>{t(meantKey(u))}</strong>
          {details!.map((d) => <span key={d as string}> · <bdi>{d}</bdi></span>)}
        </p>
      )}
    </li>
  );
}

// "What the assistant heard" (ADR 0041; test service only): newest turn first, in plain words.
export function HeardPanel({ turns, show, onShow }: { turns: Heard[]; show: boolean; onShow: (on: boolean) => void }) {
  const { t } = useI18n();
  return (
    <section className="call-heard" aria-labelledby="call-heard-h">
      <h2 id="call-heard-h">{t("call.heard.title")}</h2>
      <label className="switch-row">
        <input type="checkbox" className="switch" checked={show} onChange={(e) => {
            onShow(e.target.checked);
            e.target.blur(); // Space stops the assistant, not this box
          }} data-testid="call-heard-toggle" />
        <span>{t("call.heard.toggle")}</span>
      </label>
      {show && (
        <div className="call-heard__scroll" role="group" aria-labelledby="call-heard-h" tabIndex={0}>
          {turns.length === 0 && <p>{t("call.heard.empty")}</p>}
          <ol className="call-heard__list" reversed data-testid="call-heard-list">
            {[...turns].reverse().map((h) => <Turn key={h.n} h={h} />)}
          </ol>
          <p className="muted">{t("call.heard.help")}</p>
        </div>
      )}
    </section>
  );
}
