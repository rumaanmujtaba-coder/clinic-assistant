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
