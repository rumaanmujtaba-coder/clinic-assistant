import { useI18n } from "../i18n/I18nProvider";

/** How long ago, in one unit: "5 min", "3 h", "2 days"; null for a time still to come. */
export function useAge(): (iso: string) => string | null {
  const { t } = useI18n();
  return (iso) => {
    const min = Math.floor((Date.now() - new Date(iso).getTime()) / 60_000);
    if (Number.isNaN(min) || min < 0) return null;
    if (min < 1) return t("age.now");
    if (min < 60) return t("age.min", { n: min });
    const h = Math.floor(min / 60);
    if (h < 24) return t("age.hour", { n: h });
    const d = Math.floor(h / 24);
    return d === 1 ? t("age.day") : t("age.days", { n: d });
  };
}

/** "waiting 5 min" */
export function Waiting({ since }: { since: string }) {
  const { t } = useI18n();
  const age = useAge()(since);
  return age && <span className="nowrap">{t("age.waiting", { time: age })}</span>;
}

/** The earliest of some moments; undefined for none. */
export const oldest = <T,>(rows: T[], at: (row: T) => string): T | undefined =>
  rows.reduce<T | undefined>((a, b) => (a === undefined || at(b) < at(a) ? b : a), undefined);
