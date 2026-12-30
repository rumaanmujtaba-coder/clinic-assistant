import type { AppointmentBase, BookingResult } from "../api/types";
import { fmtDateTime } from "../format";
import { useI18n, type MessageKey } from "../i18n/I18nProvider";
import { AlertBanner } from "../components/AlertBanner";

export type ResultKind = "booked" | "rescheduled" | "cancelled" | "accepted";

const TITLE: Record<ResultKind, MessageKey> = {
  booked: "book.result.booked",
  rescheduled: "book.result.rescheduled",
  cancelled: "book.result.cancelled",
  accepted: "book.result.booked",
};
const GENERIC: Record<ResultKind, MessageKey> = {
  booked: "book.result.bookedBody",
  rescheduled: "book.result.rescheduledBody",
  cancelled: "book.result.cancelledBody",
  accepted: "book.result.bookedBody",
};

// What the patient sees after a booking action. The ONLY server text shown is
// `confirmation.text`: the gated render of an APPROVED template (CLAUDE.md rule 1). When the gate
// blocked it (text null), our own i18n string is shown instead; the booking itself stands.
export function BookingResultView({ result, kind }: { result: BookingResult<AppointmentBase>; kind: ResultKind }) {
  const { t, lang } = useI18n();
  const a = result.appointment;
  const text = result.confirmation?.text;
  return (
    <div data-testid="booking-result" tabIndex={-1}>
      <AlertBanner kind={kind === "cancelled" ? "info" : "success"} title={t(TITLE[kind])}>
        {text ? (
          <span dir="auto" data-testid="confirmation-text">
            {text}
          </span>
        ) : (
          <span>
            {t(GENERIC[kind], { when: fmtDateTime(a.starts_at, lang), provider: a.provider_name })}
          </span>
        )}
        {result.confirmation?.sms_sent && (
          <span className="result-sms">
            <span aria-hidden="true">✉ </span>
            {t("book.result.sms")}
          </span>
        )}
      </AlertBanner>
    </div>
  );
}
