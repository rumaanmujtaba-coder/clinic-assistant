import type { Urgency } from "../../api/types";

// L-2 (owner test 2026-12-24, ADR 0040): the rules and the classifier each write their own
// escalation row for one message ("cardiac_chest_pain", "classifier.cardiac_chest_pain"). Staff
// see ONE banner / row per conversation, with every reason. The rows themselves are unchanged.
// L-3: only an emergency or urgent escalation is a red flag; severity "review" (a denied term, a
// blocked message with health content, an unavailable check) is "Needs review".
export interface EscalationLike {
  id: string;
  severity: Urgency;
  reason_codes: string[];
  patient: string | null;
  raised_at: string;
  conversation_id: string | null;
}

export interface EscalationGroup {
  key: string;
  ids: string[];
  severity: Urgency;
  redFlag: boolean;
  /** Reasons of the red-flag escalations (or, without one, of all of them). */
  reasons: string[];
  /** In a red-flag group: the reasons that only need review. */
  reviewReasons: string[];
  patient: string | null;
  raisedAt: string;
  /** The newest escalation of the conversation. */
  latestAt: string;
  conversationId: string | null;
}

const RANK: Record<Urgency, number> = { emergency: 0, urgent: 1, review: 2, info: 3 };
export const isRedFlag = (severity: string) => severity === "emergency" || severity === "urgent";

/** Groups in the order the server sent the first member of each (severity first, H17-C3). */
export function groupEscalations(items: EscalationLike[]): EscalationGroup[] {
  const by = new Map<string, EscalationLike[]>();
  for (const e of items) {
    const key = e.conversation_id ?? `e:${e.id}`;
    by.set(key, [...(by.get(key) ?? []), e]);
  }
  const codes = (es: EscalationLike[]) => [...new Set(es.flatMap((e) => e.reason_codes))];
  return [...by].map(([key, es]) => {
    const red = es.filter((e) => isRedFlag(e.severity));
    const reasons = codes(red.length ? red : es);
    return {
      key,
      ids: es.map((e) => e.id),
      severity: es.reduce<Urgency>((top, e) => (RANK[e.severity] < RANK[top] ? e.severity : top), es[0].severity),
      redFlag: red.length > 0,
      reasons,
      reviewReasons: red.length ? codes(es).filter((c) => !reasons.includes(c)) : [],
      patient: es.find((e) => e.patient)?.patient ?? null,
      raisedAt: es.map((e) => e.raised_at).sort()[0],
      latestAt: es.map((e) => e.raised_at).sort().at(-1)!,
      conversationId: es[0].conversation_id,
    };
  });
}
