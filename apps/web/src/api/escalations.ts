import { apiJson } from "./http";
import type { TriageLevel } from "./triage";
import type { ChatAuthor } from "../components/ChatBubble";

// Clinician Escalations page (owner items E-y / E-z). Staff bearer token, clinician role only
// (the server answers 403 to anyone else). Closing goes through POST /escalations/{id}/resolve:
// clinic.resolve_escalation() writes a NEW resolution row and an audit entry; the escalation row
// itself never changes (CLAUDE.md rule 2).
export type EscSeverity = "emergency" | "urgent" | "review";

export interface EscTriage {
  id: string;
  urgency: TriageLevel;
  state: "draft" | "approved";
  created_at: string;
}

export interface ClinicianEscalation {
  id: string;
  severity: EscSeverity;
  reason_codes: string[];
  source: string;
  channel: string;
  raised_at: string;
  patient: { id: string; name: string | null; mrn: string | null } | null;
  conversation_ref: string | null;
  conversation_id: string | null;
  conversation_channel: string | null;
  assignee: { id: string; name: string } | null;
  assigned_to_me: boolean;
  /** A-4: the front desk assigned it to "Any clinician" and no clinician is named yet. */
  any_clinician?: boolean;
  triage: EscTriage | null;
  floor: TriageLevel;
}

export interface EscMessage {
  id: number;
  role: ChatAuthor;
  text: string;
  created_at: string;
  author: string | null;
  unclear?: boolean;
  /** Staff view (ADR 0036): typed on the browser call, or a keypad digit, instead of spoken. */
  input?: "typed" | "key";
}

export interface EscalationView extends ClinicianEscalation {
  is_open: boolean;
  resolved_at: string | null;
  resolution_reason: string | null;
  resolved_by: string | null;
  language: string | null;
  conversation_escalations: { id: string; severity: EscSeverity; reason_codes: string[]; raised_at: string; is_open: boolean }[];
  triage_results: { id: string; urgency: TriageLevel; state: string; origin: string; created_at: string; rationale: string[] }[];
  messages: EscMessage[];
}

type Tok = string | null;
const enc = encodeURIComponent;
/** A-6 server-side filters; empty values are not sent. */
export interface EscFilters {
  date_from?: string;
  date_to?: string;
  channel?: string;
  verified?: "true" | "false" | "";
  assigned?: string; // "me" | "unassigned" | a clinician's user id
}
export interface ClinicianOption {
  id: string;
  name: string;
}
export const getClinicianEscalations = (tok: Tok, filters: EscFilters = {}) =>
  apiJson<ClinicianEscalation[]>("/escalations/clinician", { staffToken: tok, query: { ...filters } });
/** Active clinician-role users (front desk + clinician may read it). */
export const getClinicians = (tok: Tok) => apiJson<ClinicianOption[]>("/escalations/clinicians", { staffToken: tok });
export const getAssignedCount = (tok: Tok) => apiJson<{ count: number }>("/escalations/assigned/count", { staffToken: tok });
export const getEscalationView = (tok: Tok, id: string) => apiJson<EscalationView>(`/escalations/${enc(id)}/view`, { staffToken: tok });
export const assignEscalation = (tok: Tok, id: string, assigneeId?: string) =>
  apiJson<{ escalation_id: string; assignee_id: string }>(`/escalations/${enc(id)}/assign`, {
    method: "POST",
    staffToken: tok,
    body: assigneeId ? { assignee_id: assigneeId } : {},
  });
export const resolveEscalation = (tok: Tok, id: string, reason: string) =>
  apiJson<{ resolution_id: string }>(`/escalations/${enc(id)}/resolve`, { method: "POST", staffToken: tok, body: { reason } });
