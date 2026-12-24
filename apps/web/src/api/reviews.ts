import { apiJson } from "./http";

// Clinician review queue (ADR 0007, ADR 0034): AI drafts waiting for approval. After-visit
// summaries now; consultation notes later. The server is the authority: it re-runs the
// deterministic checks and guard B on every draft and edit, and refuses to approve a language
// whose check did not pass (409 check_blocked) or that is no longer a draft (409 not_draft).
// Each language is approved separately; only approved languages are ever shown to a patient.
export type AvsLanguage = "en" | "ur";
export type AvsTextState = "draft" | "approved" | "rejected";
export type BlockKind = "clinical" | "unavailable";

export interface AvsCheck {
  result: "pass" | "block" | null;
  reason_code: string | null;
  codes: string[];
  block_kind: BlockKind | null;
}

export interface AvsText {
  id: string;
  language: AvsLanguage;
  body: string;
  draft_body: string;
  edited: boolean;
  state: AvsTextState;
  check: AvsCheck;
  approved_by_name: string | null;
  approved_at: string | null;
  rejection_reason: string | null;
  // D-2 (ADR 0039 §2): the same visit's last REJECTED text in this language, if any, and how this
  // draft differs from it. `identical`: approving needs an explicit confirmation.
  previous_rejected?: PreviousRejected | null;
}

export interface PreviousRejected {
  id: string;
  body: string;
  rejection_reason: string | null;
  rejected_at: string | null;
  identical: boolean;
  changes: { op: "-" | "+"; line: string }[];
}

export interface ReviewItem {
  kind: "after_visit_summary";
  summary_id: string;
  encounter_id: string;
  patient_id: string;
  patient_name: string;
  mrn: string;
  preferred_language: AvsLanguage;
  visit_date: string;
  clinician_name: string;
  created_at: string;
  model_id: string;
  prompt_version: string;
  dropped_steps: number;
  source_note: { note_version_id: string; body: string };
  facts: {
    tests: string[];
    test_labels?: { en: string[]; ur: string[] };
    referrals: string[];
    follow_ups: { kind: string; due_date: string }[];
    next_appointment: { starts_at: string; provider_name: string } | null;
  };
  texts: AvsText[];
}

export interface SummaryCandidate {
  encounter_id: string;
  patient_id: string;
  patient_name: string;
  mrn: string;
  visit_date: string;
  clinician_name: string;
  note_version_id: string;
  redraft?: boolean;
  missing_languages?: AvsLanguage[];
  rejection_reasons?: Partial<Record<AvsLanguage, string>>;
}

export interface ApproveResult {
  item: ReviewItem;
  delivered: boolean;
  sms: { sent: boolean; reason_code: string | null };
}

type Tok = string | null;
const enc = encodeURIComponent;

export const getSummaryCandidates = (tok: Tok) =>
  apiJson<SummaryCandidate[]>("/reviews/visit-summaries/candidates", { staffToken: tok });
export const draftSummary = (tok: Tok, encounter_id: string) =>
  apiJson<ReviewItem>("/reviews/visit-summaries", { method: "POST", staffToken: tok, body: { encounter_id } });
export const getReviewQueue = (tok: Tok) => apiJson<{ items: ReviewItem[] }>("/reviews/queue", { staffToken: tok });
export const editSummaryText = (tok: Tok, textId: string, body: string) =>
  apiJson<ReviewItem>(`/reviews/visit-summaries/texts/${enc(textId)}`, { method: "PUT", staffToken: tok, body: { body } });
export const approveSummaryText = (tok: Tok, textId: string, confirmIdentical = false) =>
  apiJson<ApproveResult>(`/reviews/visit-summaries/texts/${enc(textId)}/approve`, {
    method: "POST",
    staffToken: tok,
    body: { confirm_identical_to_rejected: confirmIdentical },
  });
export const rejectSummaryText = (tok: Tok, textId: string, reason: string) =>
  apiJson<ReviewItem>(`/reviews/visit-summaries/texts/${enc(textId)}/reject`, { method: "POST", staffToken: tok, body: { reason } });
