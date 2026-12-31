import type { ReactNode } from "react";
import { useI18n } from "../../i18n/I18nProvider";
import type { RedFlagAction } from "../../components/alerts/RedFlagBanner";
import { Button } from "../../components/Button";

// L-3 (ADR 0040): an open escalation that needs a nurse's review but is NOT a red flag. Neutral
// styling (the red-flag colour stays reserved, H17-C1); it still stays until one of the same three
// actions is recorded.
export function NeedsReviewBanner({ title, patient, when, onAction, busy = false }: {
  title: ReactNode;
  patient: string;
  when: string;
  onAction: (action: RedFlagAction) => void;
  busy?: boolean;
}) {
  const { t } = useI18n();
  return (
    <div className="alert alert--info" role="status" data-testid="review-banner">
      <span className="alert__icon" aria-hidden="true">◔</span>
      <div className="stack">
        <p className="alert__title">
          <span>{t("fd.review.label")}:</span> <span dir="auto">{title}</span>
        </p>
        <p className="alert__body">
          <bdi>{t("redflag.patient", { patient })}</bdi> · <bdi>{t("redflag.when", { when })}</bdi>
        </p>
        <div className="row" role="group" aria-label={t("redflag.actionsLabel")}>
          <Button variant="secondary" disabled={busy} onClick={() => onAction("takeOver")}>{t("redflag.takeOver")}</Button>
          <Button variant="secondary" disabled={busy} onClick={() => onAction("assign")}>{t("redflag.assign")}</Button>
          <Button variant="secondary" disabled={busy} onClick={() => onAction("call")}>{t("redflag.call")}</Button>
        </div>
      </div>
    </div>
  );
}
