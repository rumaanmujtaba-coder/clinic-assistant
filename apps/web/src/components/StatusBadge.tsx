import { useI18n, type MessageKey } from "../i18n/I18nProvider";

// Every status is icon + text, never colour alone (H17-C1, ui-guidelines §3).
export type BadgeKind =
  | "draft" | "aiDraft" | "approved" | "rejected" | "superseded"
  | "redFlag" | "blocked" | "takeover" | "verified" | "unverified";

export const BADGES: Record<BadgeKind, { icon: string; label: MessageKey; tone: string }> = {
  draft: { icon: "✎", label: "badge.draft", tone: "neutral" },
  aiDraft: { icon: "✦", label: "badge.aiDraft", tone: "accent" },
  approved: { icon: "✓", label: "badge.approved", tone: "ok" },
  rejected: { icon: "✕", label: "badge.rejected", tone: "neutral" },
  superseded: { icon: "↻", label: "badge.superseded", tone: "neutral" },
  redFlag: { icon: "⚠", label: "badge.redFlag", tone: "redflag" }, // styled in alerts/redflag.css
  blocked: { icon: "⛔", label: "badge.blocked", tone: "warning" },
  takeover: { icon: "⏸", label: "badge.takeover", tone: "accent" },
  verified: { icon: "✓", label: "badge.verified", tone: "ok" },
  unverified: { icon: "?", label: "badge.unverified", tone: "warning" },
};

/** Small count of open red flags for the menu: ⚠ and the number, in words for screen readers. */
export function RedFlagCount({ n }: { n: number }) {
  const { t } = useI18n();
  return (
    <span className="badge badge--redflag badge--count" data-kind="redFlag">
      <span className="badge__icon" aria-hidden="true">⚠</span>
      <span aria-hidden="true">{n}</span>
      <span className="visually-hidden">{t("nav.count.redFlags", { n })}</span>
    </span>
  );
}

export type Tone = "flag" | "warning" | "review" | "none";

/** The one colour of a card: an emergency, and every urgent ESCALATION, is a red flag (L-3, ADR 0040);
 * another urgent item is a warning. The same tone gives the pill and the stripe. */
export function severityTone(level: string, escalation = false): Tone {
  if (level === "emergency" || (escalation && level === "urgent")) return "flag";
  return level === "urgent" ? "warning" : level === "review" || level === "soon" ? "review" : "none";
}
const LEVEL_ICON: Record<string, string> = { emergency: "‼", urgent: "⚠", review: "◔", soon: "◔", info: "ℹ", routine: "○" };
const TONE_CLASS: Record<Tone, string> = { flag: "badge--redflag", warning: "badge--warning", review: "badge--accent", none: "" };

/** How serious, once per card: symbol + word. */
export function SeverityPill({ level, escalation = false }: { level: string; escalation?: boolean }) {
  const { t, tOr } = useI18n();
  const tone = severityTone(level, escalation);
  return (
    <span className={`badge ${TONE_CLASS[tone]}`} data-urgency={level} data-kind={tone === "flag" ? "redFlag" : undefined}>
      <span className="badge__icon" aria-hidden="true">{LEVEL_ICON[level] ?? "ℹ"}</span>
      <span className="badge__text">{tOr(`urgency.${level}`, t("urgency.info"))}</span>
    </span>
  );
}

export function StatusBadge({ kind }: { kind: BadgeKind }) {
  const { t } = useI18n();
  const b = BADGES[kind];
  const toneClass = b.tone === "neutral" ? "" : `badge--${b.tone}`;
  return (
    <span className={`badge ${toneClass}`} data-kind={kind}>
      <span className="badge__icon" aria-hidden="true">{b.icon}</span>
      <span className="badge__text">{t(b.label)}</span>
    </span>
  );
}
