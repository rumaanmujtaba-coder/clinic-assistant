import { useI18n } from "../i18n/I18nProvider";
import { AlertBanner } from "../components/AlertBanner";
import { ClinicPhone } from "./ClinicPhone";
import { usePatientSession } from "./PatientSession";

// Shown on every patient page when GET /public/status says the assistant is "limited" or the
// call fails. Booking on these pages does not use any AI model (H13-C1), so it keeps working.
export function DegradedBanner() {
  const { t } = useI18n();
  const { assistant } = usePatientSession();
  if (assistant !== "limited") return null;
  return (
    <div data-testid="degraded-banner">
      <AlertBanner kind="degraded" title={t("book.degraded.title")}>
        {t("book.degraded.body")} <ClinicPhone />
      </AlertBanner>
    </div>
  );
}
