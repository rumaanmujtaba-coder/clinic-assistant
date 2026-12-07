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
export interface Appointment {
  id: string;
  slot_id: string;
  provider_id: string;
  provider_name: string;
  specialty: string;
  starts_at: string;
  ends_at: string;
  status: AppointmentStatus;
  booked_via: string;
}

export interface BookingResult {
  appointment: Appointment;
  confirmation: { sent: boolean; text: string | null; sms_sent: boolean };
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
}

export interface StaffMessageResult {
  id: string;
  status: "sent" | "blocked";
  reason_code: string | null;
  human_authored: true;
}
export interface StaffMessage {
  id: string;
  patient_id: string;
  author: string;
  body: string;
  status: "sent" | "blocked";
  reason_code: string | null;
  human_authored: true;
  created_at: string;
}
