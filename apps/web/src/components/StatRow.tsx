import type { ReactNode } from "react";
import { Link } from "react-router";
import { Icon, type IconName } from "./Icon";

export interface Stat {
  key: string;
  icon: IconName;
  label: string;
  n: ReactNode;
  sub?: ReactNode;
  /** Open red flags only: the reserved look (alerts/redflag.css), with its icon and words. */
  flag?: boolean;
  /** Pressing it filters the list (`pressed`) or goes to a place on the page. */
  onClick?: () => void;
  pressed?: boolean;
  to?: string;
}

/** The figures a page leads with, from the list it has already loaded. Give it only figures that are
 * known: a list that could not be read has no row (never a reassuring 0). */
export function StatRow({ label, items }: { label: string; items: Stat[] }) {
  return (
    <ul className="stat-row" aria-label={label} data-testid="stats">
      {items.map((s) => {
        const inner = (
          <>
            <span className="widget__icon"><Icon name={s.icon} /></span>{" "}
            <span className={`stat__n${typeof s.n === "number" ? "" : " stat__n--text"}`}>{s.n}</span>{" "}
            <span className="stat__label">{s.label}</span>
            {s.sub && <> <span className="stat__sub">{s.sub}</span></>}
          </>
        );
        const cls = `stat${s.flag ? " stat--flag" : ""}`;
        // Nothing to show = nothing to press, unless it is the filter that is on now.
        const live = s.onClick && (s.n !== 0 || s.pressed);
        return (
          <li key={s.key} data-stat={s.key}>
            {s.to ? (
              <Link className={`${cls} stat--on`} to={s.to}>{inner}</Link>
            ) : live ? (
              <button type="button" className={`${cls} stat--on`} aria-pressed={s.pressed} onClick={s.onClick}>{inner}</button>
            ) : (
              <div className={cls}>{inner}</div>
            )}
          </li>
        );
      })}
    </ul>
  );
}
