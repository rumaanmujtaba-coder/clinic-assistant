import { useI18n, type MessageKey } from "../i18n/I18nProvider";

// System-health states for the admin dashboard (Phase 13). Icon + text, never colour alone
// (H17-C1, ui-guidelines §3). Deliberately separate from StatusBadge (clinical artifact states)
// and never in the reserved red-flag styling: a health problem is a warning, not a red flag.
export type HealthKind =
  | "up" | "down" | "notProbed" | "unknown" | "ok" | "alert"
  | "fresh" | "stale" | "missing" | "invalid" | "intact" | "broken";

export const HEALTH_BADGES: Record<HealthKind, { icon: string; label: MessageKey; tone: "" | "badge--ok" | "badge--warning" | "badge--accent" }> = {
  up: { icon: "✓", label: "health.up", tone: "badge--ok" },
  down: { icon: "✕", label: "health.down", tone: "badge--warning" },
  notProbed: { icon: "○", label: "health.notProbed", tone: "" },
  unknown: { icon: "?", label: "health.unknown", tone: "badge--warning" },
  ok: { icon: "✓", label: "health.ok", tone: "badge--ok" },
  alert: { icon: "⚠", label: "health.alert", tone: "badge--warning" },
  fresh: { icon: "✓", label: "health.fresh", tone: "badge--ok" },
  stale: { icon: "◔", label: "health.stale", tone: "badge--warning" },
  missing: { icon: "—", label: "health.missing", tone: "badge--warning" },
  invalid: { icon: "✕", label: "health.invalid", tone: "badge--warning" },
  intact: { icon: "✓", label: "health.intact", tone: "badge--ok" },
  broken: { icon: "⚠", label: "health.broken", tone: "badge--warning" },
};

export function HealthBadge({ kind }: { kind: HealthKind }) {
  const { t } = useI18n();
  const b = HEALTH_BADGES[kind] ?? HEALTH_BADGES.unknown;
  return (
    <span className={`badge ${b.tone}`} data-health={kind}>
      <span className="badge__icon" aria-hidden="true">{b.icon}</span>
      <span className="badge__text">{t(b.label)}</span>
    </span>
  );
}

const SERVICE: Record<string, HealthKind> = { up: "up", down: "down", not_probed: "notProbed", unknown: "unknown", stale: "stale" };
export const serviceKind = (s: string): HealthKind => SERVICE[s] ?? "unknown";
