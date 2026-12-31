import type { ReactNode } from "react";
import { Link } from "react-router";
import { useI18n } from "../i18n/I18nProvider";
import { Icon, type IconName } from "./Icon";

// One card on a home page: what it is, how many, and the next few. The heading is a real link whose
// hit area is the whole card (app.css); buttons inside stay usable above it.
// `state`: "loading" = still bars; "error" = says so and shows NO number (never a reassuring 0).
export function Widget({ to, icon, title, count, state = "ready", empty, children, className = "", flag, testId, wide }: {
  to: string;
  icon: IconName;
  title: string;
  count?: number;
  state?: "loading" | "error" | "ready";
  /** Shown instead of the children when there is nothing. */
  empty?: string;
  children?: ReactNode;
  className?: string;
  flag?: ReactNode;
  testId?: string;
  wide?: boolean;
}) {
  const { t } = useI18n();
  return (
    <section className={`widget ${wide ? "widget--wide " : ""}${className}`} data-testid={testId}>
      <div className="widget__head">
        <span className="widget__icon"><Icon name={icon} /></span>
        <h2><Link className="widget__open" to={to}>{title}</Link></h2>
        {flag}
        {state === "ready" && count !== undefined && <strong className="widget__count">{count}</strong>}
      </div>
      {state === "loading" ? (
        <>
          <p className="visually-hidden" role="status">{t("common.loading")}</p>
          <div className="skeleton skeleton--rows" aria-hidden="true"><span /><span /></div>
        </>
      ) : state === "error" ? (
        <p className="widget__error"><span aria-hidden="true">⚠ </span>{t("home.failed")}</p>
      ) : empty ? (
        <p className="muted">{empty}</p>
      ) : (
        children
      )}
    </section>
  );
}

export function Rows({ children }: { children: ReactNode }) {
  return <ul className="widget__rows">{children}</ul>;
}
