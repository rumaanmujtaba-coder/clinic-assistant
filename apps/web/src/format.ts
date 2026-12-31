import type { Lang } from "./i18n/I18nProvider";

// Dates and times from the API are ISO-8601 (UTC); they are shown in the browser's time zone.
// Wrap the results in <bdi> inside Urdu text (ui-guidelines §4).
const LOCALE: Record<Lang, string> = { en: "en-GB", ur: "ur-PK" };

function valid(d: Date): boolean {
  return !Number.isNaN(d.getTime());
}

export function fmtDateTime(iso: string, lang: Lang): string {
  const d = new Date(iso);
  if (!valid(d)) return iso;
  return new Intl.DateTimeFormat(LOCALE[lang], { weekday: "short", day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }).format(d);
}

export function fmtTime(iso: string, lang: Lang): string {
  const d = new Date(iso);
  if (!valid(d)) return iso;
  return new Intl.DateTimeFormat(LOCALE[lang], { hour: "2-digit", minute: "2-digit" }).format(d);
}

/** A plain `YYYY-MM-DD` date (no time zone shift). */
export function fmtDay(day: string, lang: Lang): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(day);
  if (!m) return day;
  const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
  return new Intl.DateTimeFormat(LOCALE[lang], { weekday: "short", day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }).format(d);
}

/** Today's local date as `YYYY-MM-DD`. */
export function todayLocal(now: Date = new Date()): string {
  const p = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`;
}

export function addDays(day: string, n: number): string {
  const [y, m, d] = day.split("-").map(Number);
  return todayLocal(new Date(y, m - 1, d + n));
}

/** The language to mark free text with, so Urdu script gets Nastaliq and its line height inside
 * the English UI (and Latin script gets the Latin font inside the Urdu UI). */
export function textLang(text: string): Lang {
  return /[\u0600-\u06FF]/.test(text) ? "ur" : "en";
}

/** A time or number placed inside a translated sentence keeps its own direction (like <bdi>). */
export const isolate = (s: string): string => `\u2068${s}\u2069`;
