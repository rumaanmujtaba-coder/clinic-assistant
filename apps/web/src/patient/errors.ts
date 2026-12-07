import { ApiError } from "../api/http";
import type { MessageKey } from "../i18n/I18nProvider";

/** Map an API error to patient-facing text (409 slot_taken / offer_not_live, 404, network…). */
export function patientErrorKey(err: unknown): MessageKey {
  if (err instanceof ApiError) {
    if (err.status === 409 && err.detail === "slot_taken") return "book.error.slotTaken";
    if (err.status === 409 && err.detail === "offer_not_live") return "book.error.offerNotLive";
    if (err.status === 404) return "book.error.notFound";
    if (err.status === 422) return "book.error.invalid";
    if (err.status === 0) return "book.error.network";
  }
  return "book.error.generic";
}

/** 401 verification_required: the session ended (30 min) or is missing. */
export function isSessionEnded(err: unknown): boolean {
  return err instanceof ApiError && err.status === 401;
}
