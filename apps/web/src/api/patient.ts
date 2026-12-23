import { apiJson, apiRequest } from "./http";
import type {
  PatientAppointment,
  PatientBookingResult,
  PatientMessage,
  PatientVisitSummaries,
  Provider,
  PublicStatus,
  Slot,
  VerifyConfirmResult,
  VerifyStartResult,
  WaitlistEntry,
} from "./types";

// Public (no auth, no PHI) and verified-patient endpoints (docs/design/frontdesk-api.md).
export const getStatus = () => apiJson<PublicStatus>("/public/status");
export const getSpecialties = () => apiJson<string[]>("/public/specialties");
export const getProviders = (specialty?: string) => apiJson<Provider[]>("/public/providers", { query: { specialty } });
export const getSlots = (q: { date: string; specialty?: string; provider_id?: string }) =>
  apiJson<Slot[]>("/public/slots", { query: q });

export const verifyStart = (body: { mrn?: string; phone?: string; dob: string; language: "en" | "ur" }) =>
  apiJson<VerifyStartResult>("/patient/verify/start", { method: "POST", body });
export const verifyConfirm = (body: { verification_id: string; code: string }) =>
  apiJson<VerifyConfirmResult>("/patient/verify/confirm", { method: "POST", body });
export async function patientLogout(token: string): Promise<void> {
  try {
    await apiRequest("/patient/logout", { method: "POST", patientToken: token });
  } catch {
    /* the local session is cleared regardless */
  }
}

export const listAppointments = (tok: string) => apiJson<PatientAppointment[]>("/patient/appointments", { patientToken: tok });
export const book = (tok: string, slot_id: string) =>
  apiJson<PatientBookingResult>("/patient/appointments", { method: "POST", body: { slot_id }, patientToken: tok });
export const reschedule = (tok: string, id: string, slot_id: string) =>
  apiJson<PatientBookingResult>(`/patient/appointments/${encodeURIComponent(id)}/reschedule`, { method: "POST", body: { slot_id }, patientToken: tok });
export const cancel = (tok: string, id: string) =>
  apiJson<PatientBookingResult>(`/patient/appointments/${encodeURIComponent(id)}/cancel`, { method: "POST", patientToken: tok });

export const listMyMessages = (tok: string) => apiJson<PatientMessage[]>("/patient/messages", { patientToken: tok });
export const listVisitSummaries = (tok: string) =>
  apiJson<PatientVisitSummaries>("/patient/visit-summaries", { patientToken: tok });

export const listWaitlist = (tok: string) => apiJson<WaitlistEntry[]>("/patient/waitlist", { patientToken: tok });
export const joinWaitlist = (tok: string, body: { specialty?: string; provider_id?: string; earliest: string; latest: string }) =>
  apiJson<WaitlistEntry>("/patient/waitlist", { method: "POST", body, patientToken: tok });
export const acceptOffer = (tok: string, offerId: string) =>
  apiJson<PatientBookingResult>(`/patient/waitlist/offers/${encodeURIComponent(offerId)}/accept`, { method: "POST", patientToken: tok });
export const declineOffer = (tok: string, offerId: string) =>
  apiJson<WaitlistEntry>(`/patient/waitlist/offers/${encodeURIComponent(offerId)}/decline`, { method: "POST", patientToken: tok });
