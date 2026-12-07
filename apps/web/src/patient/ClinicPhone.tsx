import { useI18n } from "../i18n/I18nProvider";
import { usePatientSession } from "./PatientSession";

// The clinic phone number from GET /public/status, or a generic "call the front desk" line when
// the status call failed (the front desk is never unreachable, CLAUDE.md rule 1).
export function ClinicPhone() {
  const { t } = useI18n();
  const { clinicPhone } = usePatientSession();
  if (!clinicPhone) return <>{t("book.phone.unknown")}</>;
  return (
    <>
      {t("book.phone.label")}{" "}
      <a href={`tel:${clinicPhone.replace(/[^\d+]/g, "")}`} dir="ltr">
        <bdi>{clinicPhone}</bdi>
      </a>
    </>
  );
}
