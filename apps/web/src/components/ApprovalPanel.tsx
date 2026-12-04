import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useI18n } from "../i18n/I18nProvider";
import { Button } from "./Button";
import { TextArea } from "./Field";
import { StatusBadge } from "./StatusBadge";

// Source ‖ draft, side by side (ui-guidelines §6/§8). Approve has NO keyboard shortcut and
// always needs a click plus a confirmation dialog (§5). Reject needs a reason.
// The UI never decides an approval: onApprove/onReject call the server, which enforces the
// draft → approved state machine (CLAUDE.md rule 3).
export function ApprovalPanel({ source, draft, citations = [], onApprove, onReject, onCitation, auditHref }: {
  source: ReactNode;
  draft: ReactNode;
  citations?: { id: string; n: number }[];
  onApprove: () => void;
  onReject: (reason: string) => void;
  onCitation?: (id: string) => void;
  auditHref?: string;
}) {
  const { t } = useI18n();
  const [confirming, setConfirming] = useState(false);
  const [reason, setReason] = useState("");
  const [reasonError, setReasonError] = useState<string | undefined>();
  const dialogRef = useRef<HTMLDialogElement>(null);
  const titleId = useId();

  useEffect(() => {
    const d = dialogRef.current;
    if (!d) return;
    if (confirming && !d.open) {
      // showModal() makes the rest of the page inert (focus stays in the dialog).
      if (typeof d.showModal === "function") d.showModal();
      else d.setAttribute("open", "");
    } else if (!confirming && d.open) {
      if (typeof d.close === "function") d.close();
      else d.removeAttribute("open");
    }
  }, [confirming]);

  function reject() {
    if (!reason.trim()) {
      setReasonError(t("approval.reasonRequired"));
      return;
    }
    setReasonError(undefined);
    onReject(reason.trim());
  }

  return (
    <div className="approval">
      <section className="approval__pane" aria-label={t("approval.source")}>
        <h3>{t("approval.source")}</h3>
        <div dir="auto">{source}</div>
      </section>
      <section className="approval__pane" aria-label={t("approval.draft")}>
        <h3>
          {t("approval.draft")} <StatusBadge kind="aiDraft" />
        </h3>
        <div dir="auto">{draft}</div>
        {citations.length > 0 && (
          <p className="row">
            {citations.map((c) => (
              <button key={c.id} type="button" className="citation-chip" onClick={() => onCitation?.(c.id)}>
                <span aria-hidden="true">⧉</span> {t("approval.citation", { n: c.n })}
              </button>
            ))}
          </p>
        )}
      </section>
      <div className="approval__actions">
        <Button variant="primary" onClick={() => setConfirming(true)}>
          {t("approval.approve")}
        </Button>
        <div className="stack approval__reason">
          <TextArea label={t("approval.rejectReason")} value={reason} error={reasonError} onChange={(e) => setReason(e.target.value)} rows={2} />
        </div>
        <Button variant="secondary" onClick={reject}>
          {t("approval.reject")}
        </Button>
        {auditHref && <a href={auditHref}>{t("approval.auditTrail")}</a>}
      </div>
      <dialog ref={dialogRef} className="card" aria-labelledby={titleId} onCancel={() => setConfirming(false)}>
        <p id={titleId}>{t("approval.confirm")}</p>
        <div className="row">
          <Button
            variant="primary"
            onClick={() => {
              setConfirming(false);
              onApprove();
            }}
          >
            {t("approval.confirmYes")}
          </Button>
          <Button variant="secondary" onClick={() => setConfirming(false)} autoFocus>
            {t("approval.cancel")}
          </Button>
        </div>
      </dialog>
    </div>
  );
}
