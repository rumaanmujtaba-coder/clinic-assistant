import type { AppointmentStatus, WaitlistStatus } from "../api/types";
import { useI18n, type MessageKey } from "../i18n/I18nProvider";

// Everyday booking states as soft badges: symbol + text, never colour alone. Green = settled, amber =
// still waiting, blue = needs an answer. Never the reserved red (H17-C1); clinical states and the red
// flag are in StatusBadge.
type Look = { icon: string; tone: "" | "badge--ok" | "badge--warning" | "badge--accent" };

export const APPT_STATUS_KEY: Record<AppointmentStatus, MessageKey> = {
  booked: "appt.status.booked",
  cancelled: "appt.status.cancelled",
  completed: "appt.status.completed",
  no_show: "appt.status.no_show",
};
const APPT: Record<AppointmentStatus, Look> = {
  booked: { icon: "✓", tone: "badge--ok" },
  cancelled: { icon: "✕", tone: "" },
  completed: { icon: "●", tone: "" },
  no_show: { icon: "○", tone: "badge--warning" },
};
const WAIT: Record<WaitlistStatus, Look> = {
  waiting: { icon: "◔", tone: "badge--warning" },
  offered: { icon: "★", tone: "badge--accent" },
  accepted: { icon: "✓", tone: "badge--ok" },
  declined: { icon: "✕", tone: "" },
  expired: { icon: "○", tone: "" },
  cancelled: { icon: "✕", tone: "" },
};

function Badge({ look, label }: { look: Look; label: string }) {
  return (
    <span className={`badge ${look.tone}`}>
      <span className="badge__icon" aria-hidden="true">{look.icon}</span>
      <span className="badge__text">{label}</span>
    </span>
  );
}

export function ApptBadge({ status }: { status: AppointmentStatus }) {
  const { t } = useI18n();
  return <Badge look={APPT[status] ?? APPT.booked} label={t(APPT_STATUS_KEY[status] ?? "appt.status.booked")} />;
}

export function WaitBadge({ status }: { status: WaitlistStatus }) {
  const { t } = useI18n();
  return <Badge look={WAIT[status] ?? WAIT.waiting} label={t(`waitlist.status.${status}` as MessageKey)} />;
}
