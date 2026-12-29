// Types of docs/design/frontdesk-api.md (v1). Code against that contract exactly.

export interface PublicStatus {
  assistant: "available" | "limited";
  clinic_phone: string;
}

export interface Provider {
  id: string;
  display_name: string;
  specialty: string;
}

export interface Slot {
  id: string;
  provider_id: string;
  provider_name: string;
  specialty: string;
  starts_at: string;
  ends_at: string;
}

export type VerifyStartStatus = "challenge_issued" | "locked" | "bad_input";
export interface VerifyStartResult {
  verification_id: string;
  status: VerifyStartStatus;
}
export type VerifyConfirmResult =
  | { status: "verified"; session_token: string; expires_at: string }
  | { status: "failed" | "locked" | "expired" };

export type AppointmentStatus = "booked" | "cancelled" | "completed" | "no_show";
// Shared by staff and patient views.
export interface AppointmentBase {
  id: string;
  slot_id: string;
  provider_id: string;
  provider_name: string;
  starts_at: string;
  ends_at: string;
  status: AppointmentStatus;
}

// Staff view (front desk).
export interface Appointment extends AppointmentBase {
  specialty: string;
  booked_via: string;
}

// What a verified patient sees of their OWN appointments: administrative fields only
// (provider, date/time, location, status). Never notes, results, diagnoses or specialty
// (owner decision 2026-12-07, H12-C3, ADR 0022).
export interface PatientAppointment extends AppointmentBase {
  location: { en: string; ur: string };
}

export interface BookingResult<A extends AppointmentBase = Appointment> {
  appointment: A;
  confirmation: { sent: boolean; text: string | null; sms_sent: boolean };
}
export type PatientBookingResult = BookingResult<PatientAppointment>;

// A staff-written message that passed the outbound checks, shown to the verified patient.
export interface PatientMessage {
  id: string;
  body: string;
  created_at: string;
}

// Clinician-approved after-visit summary (ADR 0007, ADR 0034). `texts` holds ONLY the languages
// a clinician approved; an unapproved language is never returned by the server.
export interface PatientVisitSummary {
  id: string;
  visit_date: string;
  clinician_name: string;
  texts: { en?: string; ur?: string };
  delivered_at: string | null;
}
export interface PatientVisitSummaries {
  preferred_language: "en" | "ur";
  summaries: PatientVisitSummary[];
}

export type WaitlistStatus = "waiting" | "offered" | "accepted" | "declined" | "expired" | "cancelled";
export interface WaitlistOffer {
  id: string;
  slot_id: string;
  starts_at: string;
  provider_name: string;
  expires_at: string;
}
export interface WaitlistEntry {
  id: string;
  specialty: string | null;
  provider_id: string | null;
  provider_name: string | null;
  earliest: string;
  latest: string;
  status: WaitlistStatus;
  created_at: string;
  offer: WaitlistOffer | null;
}

// ---- Front desk -------------------------------------------------------------------------
export type SlotStatus = "open" | "held" | "booked" | "blocked";
export interface ScheduleSlot {
  slot_id: string;
  starts_at: string;
  ends_at: string;
  status: SlotStatus;
  appointment: null | { id: string; patient_id: string; patient_name: string; mrn: string; status: AppointmentStatus };
}
export interface ProviderSchedule {
  provider_id: string;
  provider_name: string;
  specialty: string;
  slots: ScheduleSlot[];
}

export interface PatientHit {
  id: string;
  mrn: string;
  name: string;
  date_of_birth: string;
}

export type Priority = "emergency" | "urgent" | "soon" | "routine";
export interface StaffWaitlistEntry extends WaitlistEntry {
  patient_id: string;
  patient_name: string;
  mrn: string;
  priority: Priority;
}

export interface OutboxItem {
  id: string;
  to_number: string;
  template_key: string;
  rendered_text: string;
  created_at: string;
}

export type InboundOutcome = "accepted" | "to_front_desk" | "no_live_offer";

export type Urgency = "emergency" | "urgent" | "review" | "info";
export interface QueueItem {
  id: string;
  kind: string;
  urgency: Urgency;
  reason_codes: string[];
  patient_id: string | null;
  patient_name: string | null;
  created_at: string;
  /** Escalations only: banner actions recorded so far (H17-C2) and the chat they came from. */
  actions?: string[];
  acknowledged?: boolean;
  conversation_id?: string | null;
  /** Alerts (ADR 0030 §5): the chat / call it came from, and whether it still waits for staff. */
  channel?: "chat" | "voice" | null;
  waiting_staff?: boolean;
  /** ADR 0037: the conversation's triage level (nurse-confirmed, else proposed). */
  triage_level?: "emergency" | "urgent" | "soon" | "routine";
  triage_confirmed?: boolean;
}

/** Patient lookup (ADR 0030 §8): contact details and bookings only, no clinical data. */
export interface LookupHit {
  id: string;
  name: string;
  mrn: string;
  phone: string | null;
  preferred_language: "en" | "ur";
}
export interface LookupView extends LookupHit {
  appointments: { id: string; starts_at: string; provider_name: string; status: string }[];
  waitlist: { id: string; specialty: string | null; provider_name: string | null; earliest: string; latest: string; status: string }[];
  /** ADR 0037 (amends ADR 0030 §8): the latest NURSE-CONFIRMED triage level only. */
  triage?: { level: "emergency" | "urgent" | "soon" | "routine"; confirmed_at: string } | null;
}

/** Callback queue (ADR 0030 §5): minimal data, no name or clinical text. */
export type CallbackStatus = "open" | "called_back" | "no_answer" | "done";
export interface CallbackItem {
  id: string;
  created_at: string;
  urgency: Urgency;
  reason: "book" | "change" | "staff_unavailable" | "hung_up_waiting" | "no_slots" | "other";
  language: "en" | "ur" | null;
  phone: string | null;
  conversation_id: string | null;
  patient_id: string | null;
  status: CallbackStatus;
  status_at: string | null;
}

// block_kind: "clinical" = clinical content found (detectors or guard B); "unavailable" = the
// safety check could not run (fail closed). Either way the message was NOT sent.
export type StaffBlockKind = "clinical" | "unavailable" | null;
export interface StaffMessageResult {
  id: string;
  status: "sent" | "blocked";
  reason_code: string | null;
  block_kind: StaffBlockKind;
  human_authored: true;
}
export interface StaffMessage {
  id: string;
  patient_id: string;
  author: string;
  body: string;
  status: "sent" | "blocked";
  reason_code: string | null;
  block_kind: StaffBlockKind;
  human_authored: true;
  created_at: string;
}

// Patient AI chat (ADR 0023). Every assistant message is an approved template rendered by the
// server and sent through the outbound gate; the client only displays it.
export type ChatRole = "patient" | "assistant" | "staff";
export interface ChatMessage {
  id: number;
  role: ChatRole;
  text: string;
  template_key: string | null;
  created_at: string;
  author: string | null;
  /** Staff view only (ADR 0029 §6): drug-name correction of a patient line. */
  drug_names?: DrugNames;
  /** Staff view only (ADR 0030 §4): unclear call audio, never acted on; shown greyed out. */
  unclear?: boolean;
  /** Staff view (ADR 0036): typed on the browser call, or a keypad digit, instead of spoken. */
  input?: "typed" | "key";
  /** Staff view only (C-f, ADR 0038 §5): the checks that ran on this patient line. */
  checks?: MessageCheck[];
}
export interface DrugNames {
  unavailable?: boolean;
  marked_text?: string;
  corrections?: { heard: string; name: string; source: string }[];
  flags?: { heard: string; suggestion: string; source: string }[];
}
export interface ChatSlot {
  slot_id: string;
  provider_name: string;
  starts_at: string;
  /** U-1: choosing this time moves that appointment (the patient's own; checked server-side). */
  reschedule_of?: string;
}
/** U-1 (ADR 0038 §6): one of the verified patient's upcoming appointments (clinic records). */
export interface ChatAppointment {
  appointment_id: string;
  provider_name: string;
  starts_at: string;
}
export type ChatUi =
  | { kind: "slots"; slots: ChatSlot[]; reschedule_of?: string }
  /** C-a: identity typed in the chat already started the verification: the code stage. */
  | { kind: "verify"; verification_id?: string }
  /** U-1: "which appointment?" (at most 3 at a time; `more`: "More" asks for the next ones). */
  | { kind: "appointments"; appointments?: ChatAppointment[]; more?: boolean }
  | { kind: "booking_link" }
  | { kind: "menu" }
  /** ADR 0040: "Did you mean the doctor shown below?" (name from the provider list). */
  | { kind: "doctor_confirm"; doctor: string; options: string[] }
  | { kind: "options"; options: string[]; appointment?: ChatAppointment | null }
  | null;
/** C-f (ADR 0038 §5): which checks ran on a patient line (staff view only). */
export interface MessageCheck {
  kind: "rules" | "classifier" | "guard_b" | "models_skipped";
  input: string;
  outcome: string;
  status: string | null;
  category: string | null;
  prompt_version: string | null;
}
export interface ChatView {
  id: string;
  mode: "ai" | "human";
  verified: boolean;
  language: string;
  /** A-10: the patient pressed "End chat" (and wrote nothing since). */
  ended_by_patient?: boolean;
  messages: ChatMessage[];
}
export interface ChatTurn extends ChatView {
  new_messages: ChatMessage[];
  ui: ChatUi;
  action: string;
}
export interface ChatSummary {
  id: string;
  created_at: string;
  mode: "ai" | "human";
  channel?: "chat" | "voice";
  patient_id: string | null;
  patient_name: string | null;
  mrn: string | null;
  last_activity: string;
  urgency: Urgency | "routine";
  escalated: boolean;
  needs_staff: boolean;
  /** ADR 0030 §5: asked for a person and nobody has taken it over yet. */
  waiting_staff?: boolean;
  /** A-3: a call after hang-up, or a chat idle for the configured time. Staff cannot act on it. */
  ended?: boolean;
  ended_reason?: EndedReason | null;
  /** Phase 8 / ADR 0037: the triage level (nurse-confirmed, else proposed). */
  triage?: "emergency" | "urgent" | "soon" | "routine" | null;
  triage_confirmed?: boolean;
}
export type EndedReason = "call_ended" | "idle" | "patient_ended";
export interface ChatEscalation {
  id: string;
  severity: Urgency;
  reason_codes: string[];
  source: string;
  raised_at: string;
  open: boolean;
  actions: string[];
}
export interface StaffChatView {
  id: string;
  mode: "ai" | "human";
  channel?: "chat" | "voice";
  language: string;
  patient: { id: string; name: string; mrn: string; phone?: string | null } | null;
  escalations: ChatEscalation[];
  messages: ChatMessage[];
  /** A-3: take-over and sending are refused (409 conversation_ended); offer call / callback. */
  ended?: boolean;
  ended_reason?: EndedReason | null;
  in_callback_queue?: boolean;
}
export interface StaffChatSend extends StaffChatView {
  status: "sent" | "blocked";
  reason_code: string | null;
  block_kind: StaffBlockKind;
  reason: string | null;
}

// POST /frontdesk/waitlist/{id}/remove (front desk; reason required, staff-only)
export interface WaitlistRemoveResult {
  id: string;
  status: "removed";
  removal_id: string;
  offer_withdrawn: boolean;
  patient_notified: boolean;
  notify_reason_code: string | null;
}
