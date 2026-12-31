import { isMessageKey, type MessageKey } from "./i18n/I18nProvider";

// Reason codes in plain words (owner decision 2026-12-31). The codes come from the red-flag rules,
// the classifier, the message checks and the intake; the raw code stays in a tooltip (Reasons.tsx).
// "X" (rules) and "classifier.X" are the same reason. "X.negated" is NOT: the patient said they do
// not have it, so it keeps its own words and never merges with X. Display only: grouping, severity
// and every action still use the server's codes and rows.
type T = (key: MessageKey, vars?: Record<string, string | number>) => string;

const PATTERNS: [RegExp, MessageKey][] = [
  [/^classifier\.(error|timeout|unparseable|unavailable|queue_full)$/, "reason.aiUnavailable"],
  [/^(classifier\.low_confidence|health\.classifier_uncertain)$/, "reason.aiUnsure"],
  [/^(rules\.(unparseable_input|engine_error)|health\.rules_error)$/, "reason.rulesFailed"],
  [/^health\.suicidality$/, "reason.suicidal_ideation_self_harm"],
  [/^health\./, "reason.healthContent"],
  [/^inbound\.repeat_flag$/, "reason.inboundRepeat"],
  [/^inbound\.(unsafe|controversial|ok)$/, "reason.inboundBlocked"],
  [/^inbound\./, "reason.inboundFailed"],
  [/^(content\.|guard\.not_safe$)/, "reason.outMedical"],
  [/^identity\.locked$/, "reason.identityLocked"],
  [/^sms\.no_registered_phone$/, "reason.noPhone"],
  [/^(guard|gate|template|slot|detector|sms|identity)\.|^chat\.blocked\./, "reason.outBlocked"],
  [/^waitlist\./, "reason.waitlistReply"],
  [/^voice\.keypad\./, "reason.keypad"],
  [/^(voice\.staff_requested|chat\.human_requested)$/, "reason.askedStaff"],
  [/^chat\.message_after_escalation$/, "reason.newMessage"],
  [/^chat\.urgent_no_same_day_slot$/, "reason.noSameDay"],
  [/^voice\.(no_slots|slot_unavailable)$/, "reason.noSlot"],
  [/^voice\.consent_/, "reason.noConsent"],
  [/^voice\.emergency_transfer$/, "reason.emergencyTransfer"],
  [/^voice\.turn_timeout$/, "reason.slowReply"],
  [/^voice\.staff_unavailable$/, "reason.noAnswer"],
  [/^voice\.hung_up_waiting$/, "reason.hungUp"],
  [/^voice\.appointment_change$/, "reason.appointmentChange"],
  [/^appointment:/, "reason.appointment"],
  [/^frontdesk\.added$/, "reason.staffAdded"],
  [/^intent\.report_symptoms$/, "reason.symptoms"],
  [/^intent\.medication_question$/, "reason.medicineQuestion"],
  [/^intent\.medication_refill_request$/, "reason.refill"],
  [/^intent\.lab_result_query$/, "reason.labResult"],
  [/^drug\.unconfirmed$/, "reason.drugUnconfirmed"],
  [/^drug\.caller_confirmed$/, "reason.drugConfirmed"],
  [/^drug\.unrecognised$/, "reason.drugUnknown"],
  [/^nlu\.abusive$/, "reason.abusive"],
  [/^nlu\.out_of_scope_repeat$/, "reason.outOfScope"],
  [/^intake\.complete$/, "reason.intakeComplete"],
  [/^intake\.offer_unavailable$/, "reason.intakeNotOffered"],
  [/^intake\.incomplete$/, "reason.intakeIncomplete"],
  [/^intake\.no_raising_answer$/, "reason.intakeNothing"],
  [/^severity\.severe\.onset_today$/, "reason.severeToday"],
  [/^severity\.severe\./, "reason.severe"],
  [/^moderate\.long_term_care$/, "reason.moderateLongTerm"],
  [/^moderate\.pregnant$/, "reason.moderatePregnant"],
  [/^pregnant\.severe$/, "reason.pregnantSevere"],
];

const DENIED = /\.(negated|context_denied)$/;

export function reasonText(code: string, t: T): string {
  const hit = PATTERNS.find(([re]) => re.test(code));
  if (hit) return t(hit[1]);
  const floor = /^(escalation_floor|raised_to_floor)\.(\w+)$/.exec(code);
  if (floor && isMessageKey(`urgency.${floor[2]}`)) {
    return t(floor[1] === "escalation_floor" ? "reason.floor" : "reason.raised", { level: t(`urgency.${floor[2]}` as MessageKey) });
  }
  const base = code.replace(/^((rules|classifier|rf)\.)+/, "").replace(DENIED, "");
  const key = `reason.${base}`;
  const words = base.replace(/[._]+/g, " ").trim() || code;
  const known = isMessageKey(key);
  if (DENIED.test(code)) return t("reason.denied", { reason: known ? t(key) : words });
  // A code this list does not know is still shown, never hidden.
  return known ? t(key) : t("reason.other", { code: words });
}

export interface Reason {
  text: string;
  codes: string[];
}

/** One entry per plain-language reason, in the order given, with every raw code behind it. */
export function mergeReasons(codes: readonly string[], t: T): Reason[] {
  const by = new Map<string, string[]>();
  for (const c of new Set(codes)) {
    const text = reasonText(c, t);
    by.set(text, [...(by.get(text) ?? []), c]);
  }
  return [...by].map(([text, cs]) => ({ text, codes: cs }));
}
