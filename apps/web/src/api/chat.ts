import { apiJson } from "./http";
import type { ChatTurn, ChatUi, ChatView, ChatSummary, StaffChatSend, StaffChatView, WaitlistEntry } from "./types";

// Patient AI chat (ADR 0023). The conversation token travels only in X-Chat-Token; the verified
// patient session (if any) in X-Patient-Session. Neither ever goes into a URL.
type Tok = string | null;
const id = encodeURIComponent;

export const getChatStatus = () => apiJson<{ assistant: "available" | "limited" }>("/chat/status");
export const startChat = (language: "en" | "ur") =>
  apiJson<ChatView & { token: string }>("/chat/conversations", { method: "POST", body: { language } });
export const getChat = (chatToken: string) => apiJson<ChatView>("/chat/conversations/current", { chatToken });
export const sayChat = (chatToken: string, text: string, patientToken: Tok) =>
  apiJson<ChatTurn>("/chat/conversations/current/messages", { method: "POST", body: { text }, chatToken, patientToken });
/** A-10: the patient ends this chat (staff then see it Ended); a new chat is a new conversation. */
export const endChat = (chatToken: string) =>
  apiJson<ChatView>("/chat/conversations/current/end", { method: "POST", chatToken });
export const chatVerified = (chatToken: string, patientToken: string) =>
  apiJson<ChatView>("/chat/conversations/current/verified", { method: "POST", chatToken, patientToken });
export const chatBook = (chatToken: string, patientToken: string, slot_id: string, reschedule_of?: string) =>
  apiJson<ChatView & { appointment_id: string; ui?: ChatUi }>("/chat/conversations/current/book", {
    method: "POST",
    body: reschedule_of ? { slot_id, reschedule_of } : { slot_id },
    chatToken,
    patientToken,
  });

// Patient: leave the waitlist (verified session).
export const leaveWaitlist = (patientToken: string, waitlistId: string) =>
  apiJson<WaitlistEntry[]>(`/patient/waitlist/${id(waitlistId)}/leave`, { method: "POST", patientToken });

// Front desk (staff bearer token).
export const listChats = (tok: Tok) => apiJson<ChatSummary[]>("/frontdesk/conversations", { staffToken: tok });
export const getStaffChat = (tok: Tok, cid: string) => apiJson<StaffChatView>(`/frontdesk/conversations/${id(cid)}`, { staffToken: tok });
export const takeOver = (tok: Tok, cid: string) =>
  apiJson<StaffChatView>(`/frontdesk/conversations/${id(cid)}/takeover`, { method: "POST", staffToken: tok });
export const handBack = (tok: Tok, cid: string) =>
  apiJson<StaffChatView>(`/frontdesk/conversations/${id(cid)}/handback`, { method: "POST", staffToken: tok });
export const staffSay = (tok: Tok, cid: string, body: string) =>
  apiJson<StaffChatSend>(`/frontdesk/conversations/${id(cid)}/messages`, { method: "POST", staffToken: tok, body: { body } });
// A-3: put an ended call / idle chat on the callback queue (append-only, audited; idempotent).
export const addToCallbacks = (tok: Tok, cid: string) =>
  apiJson<StaffChatView & { status: "queued" | "already_queued" }>(`/frontdesk/conversations/${id(cid)}/callback`, { method: "POST", staffToken: tok });
// Staff quick replies (closed list of approved templates; no runtime guard B call; chat only).
export const QUICK_REPLY_KEYS = ["staff.quick.call_shortly", "staff.quick.please_hold"] as const;
export type QuickReplyKey = (typeof QUICK_REPLY_KEYS)[number];
export const staffQuickReply = (tok: Tok, cid: string, key: QuickReplyKey) =>
  apiJson<StaffChatView & { status: "sent" | "blocked"; reason_code: string | null }>(`/frontdesk/conversations/${id(cid)}/quick-replies`, {
    method: "POST",
    staffToken: tok,
    body: { key },
  });

// Red-flag banner actions (H17-C2): recorded and audited server-side; the escalation itself
// is never changed by them (only a clinician resolves it).
export type AlertAction = "take_over" | "assign_clinician" | "call_patient";
// A-4: "assign_clinician" may name an active clinician (clinicianId); omitted = "Any clinician".
// The server applies an assignment to every OPEN escalation of the same conversation.
export const alertAction = (tok: Tok, escalationId: string, action: AlertAction, clinicianId?: string) =>
  apiJson<{ actions: string[]; acknowledged: boolean; escalation_ids?: string[] }>(`/frontdesk/escalations/${id(escalationId)}/actions`, {
    method: "POST",
    staffToken: tok,
    body: clinicianId ? { action, clinician_id: clinicianId } : { action },
  });
