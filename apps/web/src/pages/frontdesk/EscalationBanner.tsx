import { useState, type FormEvent } from "react";
import type { AlertAction } from "../../api/chat";
import { getClinicians, type ClinicianOption } from "../../api/escalations";
import { fmtDateTime } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { RedFlagBanner, type RedFlagAction } from "../../components/alerts/RedFlagBanner";
import { Button } from "../../components/Button";
import { Select } from "../../components/Field";
import { Reasons } from "../../components/Reasons";
import type { EscalationGroup } from "./escalationGroups";
import { NeedsReviewBanner } from "./NeedsReviewBanner";
import { recordAlertAction } from "./recordAlertAction";
import { ErrorText, staffErrorKey, useStaffToken } from "./shared";

const ACTION: Record<RedFlagAction, AlertAction> = { takeOver: "take_over", assign: "assign_clinician", call: "call_patient" };

// The open, unacknowledged escalations of ONE conversation (H17-C2; grouped, L-2; "Needs review"
// when none is a red flag, L-3). An action is recorded for every escalation in it. The banner
// stays until the server has recorded one of its three actions (audited); only then does `onDone`
// let the owner drop it.
// "Take over" on a chat escalation also takes the conversation over.
// "Assign to clinician" (owner item A-4, 2026-12-23) first asks WHICH clinician: an active
// clinician-role user from the server, or "Any clinician". The server applies the assignment to
// every OPEN escalation of the same conversation; the front desk can never close one.
export function EscalationBanner({ group, onDone }: {
  group: EscalationGroup;
  onDone: (action: AlertAction) => void;
}) {
  const { ids, reasons, reviewReasons, patient, raisedAt, conversationId, redFlag } = group;
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<MessageKey | null>(null);
  const [picking, setPicking] = useState(false);
  const [clinicians, setClinicians] = useState<ClinicianOption[] | null>(null);
  const [choice, setChoice] = useState("");

  async function record(a: RedFlagAction, clinicianId?: string) {
    setBusy(true);
    setError(null);
    try {
      await recordAlertAction(token, ids, conversationId, ACTION[a], clinicianId);
      setPicking(false);
      onDone(ACTION[a]);
    } catch (err) {
      setError(staffErrorKey(err));
    } finally {
      setBusy(false);
    }
  }

  function act(a: RedFlagAction) {
    if (a !== "assign") {
      void record(a);
      return;
    }
    setPicking(true);
    setChoice("");
    if (clinicians === null) {
      getClinicians(token)
        .then(setClinicians)
        .catch(() => setClinicians([])); // "Any clinician" stays available
    }
  }

  function confirmAssign(e: FormEvent) {
    e.preventDefault();
    void record("assign", choice || undefined);
  }

  const Banner = redFlag ? RedFlagBanner : NeedsReviewBanner;
  const title = reasons.length ? <Reasons codes={reasons} also={reviewReasons} /> : t(redFlag ? "fd.redflag.noReason" : "fd.review.noReason");

  return (
    <div className="stack">
      <Banner
        title={title}
        patient={patient ?? t("fd.redflag.unverified")}
        when={fmtDateTime(raisedAt, lang)}
        onAction={act}
        busy={busy}
      />
      {picking && (
        <form className="card stack" onSubmit={confirmAssign} data-testid="fd-assign-form" aria-label={t("fd.assign.title")}>
          <Select
            label={t("fd.assign.label")}
            hint={t("fd.assign.hint")}
            value={choice}
            onChange={(e) => setChoice(e.target.value)}
            options={[{ value: "", label: t("esc.anyClinician") }, ...(clinicians ?? []).map((c) => ({ value: c.id, label: c.name }))]}
          />
          <div className="row">
            <Button type="submit" loading={busy} disabled={busy}>
              {t("fd.assign.confirm")}
            </Button>
            <Button variant="secondary" disabled={busy} onClick={() => setPicking(false)}>
              {t("esc.cancel")}
            </Button>
          </div>
        </form>
      )}
      <ErrorText k={error} />
    </div>
  );
}
