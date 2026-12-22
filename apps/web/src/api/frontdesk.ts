import { apiJson } from "./http";
import type {
  BookingResult,
  CallbackItem,
  CallbackStatus,
  LookupHit,
  LookupView,
  InboundOutcome,
  OutboxItem,
  PatientHit,
  ProviderSchedule,
  QueueItem,
  StaffMessage,
  StaffMessageResult,
  StaffWaitlistEntry,
  WaitlistEntry,
  WaitlistRemoveResult,
} from "./types";

// Front-desk endpoints (staff bearer token, role front_desk). No AI model behind any of them.
type Tok = string | null;
const id = encodeURIComponent;

export const getQueue = (tok: Tok) => apiJson<QueueItem[]>("/frontdesk/queue", { staffToken: tok });
export const lookupPatients = (tok: Tok, q: string) => apiJson<LookupHit[]>("/frontdesk/lookup", { staffToken: tok, query: { q } });
export const getPatientLookup = (tok: Tok, patientId: string) => apiJson<LookupView>(`/frontdesk/lookup/${id(patientId)}`, { staffToken: tok });
export const getCallbacks = (tok: Tok, includeDone = false) =>
  apiJson<CallbackItem[]>("/frontdesk/callbacks", { staffToken: tok, query: includeDone ? { include_done: "true" } : {} });
export const setCallbackOutcome = (tok: Tok, alertId: string, outcome: Exclude<CallbackStatus, "open">) =>
  apiJson<{ id: string; status: CallbackStatus }>(`/frontdesk/callbacks/${id(alertId)}/outcome`, { method: "POST", staffToken: tok, body: { outcome } });
export const getSchedule = (tok: Tok, date: string) => apiJson<ProviderSchedule[]>("/frontdesk/schedule", { staffToken: tok, query: { date } });
export const searchPatients = (tok: Tok, q: string) => apiJson<PatientHit[]>("/frontdesk/patients", { staffToken: tok, query: { q } });
export const bookFor = (tok: Tok, patient_id: string, slot_id: string) =>
  apiJson<BookingResult>("/frontdesk/appointments", { method: "POST", staffToken: tok, body: { patient_id, slot_id } });
export const rescheduleFor = (tok: Tok, apptId: string, slot_id: string) =>
  apiJson<BookingResult>(`/frontdesk/appointments/${id(apptId)}/reschedule`, { method: "POST", staffToken: tok, body: { slot_id } });
export const cancelFor = (tok: Tok, apptId: string) =>
  apiJson<BookingResult>(`/frontdesk/appointments/${id(apptId)}/cancel`, { method: "POST", staffToken: tok });
export const noShow = (tok: Tok, apptId: string) =>
  apiJson<BookingResult>(`/frontdesk/appointments/${id(apptId)}/no-show`, { method: "POST", staffToken: tok });
export const getWaitlist = (tok: Tok) => apiJson<StaffWaitlistEntry[]>("/frontdesk/waitlist", { staffToken: tok });
export const addWaitlist = (tok: Tok, body: { patient_id: string; specialty?: string; provider_id?: string; earliest: string; latest: string }) =>
  apiJson<WaitlistEntry>("/frontdesk/waitlist", { method: "POST", staffToken: tok, body });
export const removeFromWaitlist = (tok: Tok, waitlistId: string, reason: string) =>
  apiJson<WaitlistRemoveResult>(`/frontdesk/waitlist/${id(waitlistId)}/remove`, { method: "POST", staffToken: tok, body: { reason } });
export const getOutbox = (tok: Tok) => apiJson<OutboxItem[]>("/frontdesk/outbox", { staffToken: tok });
export const simulateInbound = (tok: Tok, from_number: string, body: string) =>
  apiJson<{ outcome: InboundOutcome }>("/frontdesk/sms/inbound", { method: "POST", staffToken: tok, body: { from_number, body } });
export const sendMessage = (tok: Tok, patient_id: string, body: string) =>
  apiJson<StaffMessageResult>("/frontdesk/messages", { method: "POST", staffToken: tok, body: { patient_id, body } });
export const listMessages = (tok: Tok, patient_id: string) =>
  apiJson<StaffMessage[]>("/frontdesk/messages", { staffToken: tok, query: { patient_id } });
