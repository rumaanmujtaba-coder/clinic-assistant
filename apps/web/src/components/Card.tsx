import type { ReactNode } from "react";

export type CardVariant = "default" | "interactive" | "selected";

export function Card({ title, children, variant = "default", onSelect, headingLevel = 3 }: {
  title?: string;
  children?: ReactNode;
  variant?: CardVariant;
  onSelect?: () => void;
  headingLevel?: 2 | 3 | 4;
}) {
  const H = `h${headingLevel}` as "h2" | "h3" | "h4";
  const body = (
    <>
      {title && <H className="card__title">{title}</H>}
      {children}
    </>
  );
  if (variant === "interactive" || variant === "selected") {
    // A real button: keyboard and screen-reader operable, pressed state announced.
    return (
      <button type="button" className={`card card--interactive ${variant === "selected" ? "card--selected" : ""}`} aria-pressed={variant === "selected"} onClick={onSelect}>
        {body}
      </button>
    );
  }
  return <section className="card">{body}</section>;
}
