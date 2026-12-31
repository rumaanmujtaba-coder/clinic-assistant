import { fmtDateTime, fmtShort } from "../format";
import { useI18n } from "../i18n/I18nProvider";

/** A moment, short ("Today 15:59", "Thu 24 Dec, 17:01"), on one line; the full date on hover. */
export function When({ at }: { at: string }) {
  const { t, lang } = useI18n();
  const s = fmtShort(at, lang);
  const text = s.day ? t(s.day === "today" ? "when.today" : s.day === "yesterday" ? "when.yesterday" : "when.tomorrow", { time: s.text }) : s.text;
  return (
    <time className="nowrap" dateTime={at} title={fmtDateTime(at, lang)}>
      <bdi>{text}</bdi>
    </time>
  );
}
