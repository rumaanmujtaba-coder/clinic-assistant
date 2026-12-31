import { isMessageKey, type MessageKey } from "./i18n/I18nProvider";

/** What an approved template is, in plain words ("booking.confirmed_sms" -> "Booking confirmed").
 * One this list does not know keeps its own words, readable; the raw key is always in the tooltip. */
export function templateName(key: string, t: (k: MessageKey) => string): string {
  const k = `tpl.${key}`;
  return isMessageKey(k) ? t(k) : words(key);
}

/** "guard_b.not_safe" -> "Guard b, not safe". */
export function words(code: string): string {
  const s = code.replace(/_/g, " ").replace(/\.(?=\S)/g, ", ").trim() || code;
  return s.charAt(0).toUpperCase() + s.slice(1);
}
