import { useState } from "react";
import { alertAction, takeOver, type AlertAction } from "../../api/chat";
import { fmtDateTime } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { RedFlagBanner, type RedFlagAction } from "../../components/alerts/RedFlagBanner";
import { ErrorText, staffErrorKey, useStaffToken } from "./shared";

const ACTION: Record<RedFlagAction, AlertAction> = { takeOver: "take_over", assign: "assign_clinician", call: "call_patient" };

// One open, unacknowledged red-flag escalation (H17-C2). The banner stays until the server has
// recorded one of its three actions (audited); only then does `onDone` let the owner drop it.
// "Take over" on a chat escalation also takes the conversation over.
export function EscalationBanner({ escalationId, reasons, patient, raisedAt, conversationId, onDone }: {
  escalationId: string;
  reasons: string[];
  patient: string | null;
  raisedAt: string;
  conversationId?: string | null;
  onDone: (action: AlertAction) => void;
}) {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<MessageKey | null>(null);

  async function act(a: RedFlagAction) {
    setBusy(true);
    setError(null);
    try {
      await alertAction(token, escalationId, ACTION[a]);
      if (a === "takeOver" && conversationId) {
        try {
          await takeOver(token, conversationId);
        } catch {
          /* the action is recorded; the conversation view shows the mode */
        }
      }
      onDone(ACTION[a]);
    } catch (err) {
      setError(staffErrorKey(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack">
      <RedFlagBanner
        title={reasons.join(", ") || t("fd.redflag.noReason")}
        patient={patient ?? t("fd.redflag.unverified")}
        when={fmtDateTime(raisedAt, lang)}
        onAction={(a) => void act(a)}
        busy={busy}
      />
      <ErrorText k={error} />
    </div>
  );
}
