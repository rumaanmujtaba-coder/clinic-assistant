import { alertAction, takeOver, type AlertAction } from "../../api/chat";

/** Records one of the three audited actions for the escalations of ONE conversation (H17-C2).
 * "Assign" is applied by the server to every open escalation of the conversation (A-4). "Take over"
 * also takes the conversation itself over. */
export async function recordAlertAction(token: string | null, ids: string[], conversationId: string | null, action: AlertAction, clinicianId?: string): Promise<void> {
  for (const id of action === "assign_clinician" ? ids.slice(0, 1) : ids) await alertAction(token, id, action, clinicianId);
  if (action === "take_over" && conversationId) {
    try {
      await takeOver(token, conversationId);
    } catch {
      /* the action is recorded; the conversation view shows the mode */
    }
  }
}
