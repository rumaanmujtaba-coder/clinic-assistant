import { useEffect, useState } from "react";
import { useI18n } from "../i18n/I18nProvider";

/** Whole minutes until `iso`, rounded down (never promises more time than there is). */
export function minutesLeft(iso: string, now: number = Date.now()): number {
  return Math.floor((new Date(iso).getTime() - now) / 60_000);
}

// Time left on a waitlist offer. Display only: the server decides whether an offer is still live,
// so the buttons stay as they are. Not a live region (it would be read out every minute).
export function OfferCountdown({ expiresAt }: { expiresAt: string }) {
  const { t } = useI18n();
  const [, tick] = useState(0);
  useEffect(() => {
    const h = window.setInterval(() => tick((n) => n + 1), 15_000);
    return () => window.clearInterval(h);
  }, []);
  const m = minutesLeft(expiresAt);
  if (Number.isNaN(m)) return null;
  return (
    <p className="countdown" data-testid="offer-countdown">
      <span aria-hidden="true">◷ </span>
      {m < 0
        ? t("waitlist.offer.maybeEnded")
        : m < 1
          ? t("waitlist.offer.leftUnderMinute")
          : m < 60
            ? t("waitlist.offer.leftMinutes", { m })
            : t("waitlist.offer.leftHours", { h: Math.floor(m / 60), m: m % 60 })}
    </p>
  );
}
