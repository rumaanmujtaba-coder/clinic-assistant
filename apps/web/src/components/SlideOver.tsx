import { useEffect, useId, useRef, type ReactNode } from "react";
import { useI18n } from "../i18n/I18nProvider";
import { Icon } from "./Icon";

/** The details of one row: beside the list on wide screens, a card above it on smaller ones
 * (app.css). It takes the focus when it opens and gives it back when it closes. Give it
 * `key={row id}` so another row opens a fresh panel. */
export function SlideOver({ title, onClose, testId, children }: { title: ReactNode; onClose: () => void; testId?: string; children: ReactNode }) {
  const { t } = useI18n();
  const id = useId();
  const head = useRef<HTMLHeadingElement>(null);
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    head.current?.focus();
    return () => {
      if (before?.isConnected) before.focus();
    };
  }, []);
  return (
    <section
      className="card stack slide-over"
      aria-labelledby={id}
      data-testid={testId}
      onKeyDown={(e) => {
        // Not while typing: Escape must not throw away what was written.
        if (e.key === "Escape" && !(e.target as HTMLElement).closest("input, textarea, select")) onClose();
      }}
    >
      <button type="button" className="icon-btn slide-over__close" aria-label={t("esc.panel.hide")} title={t("esc.panel.hide")} onClick={onClose}>
        <Icon name="close" />
      </button>
      <h2 id={id} ref={head} tabIndex={-1}>{title}</h2>
      {children}
    </section>
  );
}

export function Facts({ rows }: { rows: [label: string, value: ReactNode][] }) {
  return (
    <dl className="kv">
      {rows.map(([label, value]) => (
        <div className="kv__row" key={label}>
          <dt>{label}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}
