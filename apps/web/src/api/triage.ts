import { apiJson } from "./http";

// Nurse triage console (ADR 0024 §4; H02-C1, H02-C2). Staff bearer token, nurse or clinician.
// The server (clinic.confirm_triage, SECURITY DEFINER, audited) is the authority: it refuses a
// level below an open escalation (409 below_escalation_floor) and anything but a draft. The page
// only mirrors that rule so a nurse is never offered a level the database would refuse.
export type TriageLevel = "routine" | "soon" | "urgent" | "emergency";
export const TRIAGE_LEVELS: readonly TriageLevel[] = ["routine", "soon", "urgent", "emergency"];

export interface TriageDraft {
  id: string;
  /** The level served for confirmation: the stored draft raised to the CURRENT floor (E-x). */
  proposed: TriageLevel;
  /** The stored draft's own level (a snapshot from when the intake closed). */
  stored_proposed?: TriageLevel;
  raised_to_floor?: boolean;
  /** Levels the server would accept (never below the floor). */
  allowed_levels?: TriageLevel[];
  rationale: string[];
  created_at: string;
  /** null = the chat/call was not verified (T-17); `linked_via: "conversation"` = verified later
   *  in that conversation (derived on the server, the draft row is never edited). */
  patient: { id: string; name: string; mrn: string; linked_via?: "intake" | "conversation" } | null;
  conversation_id: string | null;
  open_escalations: string[];
  floor: TriageLevel;
  answers: Record<string, string>;
  complaint: string | null;
}

type Tok = string | null;
export const getTriageDrafts = (tok: Tok) => apiJson<TriageDraft[]>("/triage/drafts", { staffToken: tok });
export const confirmTriage = (tok: Tok, id: string, urgency: TriageLevel, reason?: string) =>
  apiJson<{ id: string; urgency: TriageLevel; changed: boolean }>(`/triage/${encodeURIComponent(id)}/confirm`, {
    method: "POST",
    staffToken: tok,
    body: reason ? { urgency, reason } : { urgency },
  });

/** Levels a nurse may choose: never below the open-escalation floor (H02-C2). */
export const allowedLevels = (floor: TriageLevel): TriageLevel[] => TRIAGE_LEVELS.slice(TRIAGE_LEVELS.indexOf(floor));
