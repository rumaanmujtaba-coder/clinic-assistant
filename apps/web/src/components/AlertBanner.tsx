import type { ReactNode } from "react";
import { useI18n } from "../i18n/I18nProvider";

// Non-safety banners: info, warning, system degraded. Red-flag alerts are a separate
// component (alerts/RedFlagBanner) and never use this one.
export type AlertKind = "info" | "success" | "warning" | "degraded";

const ICON: Record<AlertKind, string> = { info: "ℹ", success: "✓", warning: "⚠", degraded: "⏻" };

export function AlertBanner({ kind, title, children }: { kind: AlertKind; title?: string; children?: ReactNode }) {
  const { t } = useI18n();
  const heading = title ?? t(kind === "info" || kind === "success" ? "alert.info.title" : kind === "warning" ? "alert.warning.title" : "alert.degraded.title");
  return (
    <div className={`alert alert--${kind}`} role="status">
      <span className="alert__icon" aria-hidden="true">{ICON[kind]}</span>
      <div>
        <p className="alert__title">{heading}</p>
        {children && <p className="alert__body">{children}</p>}
      </div>
    </div>
  );
}
