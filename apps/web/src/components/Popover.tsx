import { useEffect, useId, useRef, useState, type ReactNode } from "react";

/** A button that shows a small panel. Escape or a click / focus outside closes it; Escape puts the
 * focus back on the button. `children` gets a function that closes it (after a choice). */
export function Popover({ button, buttonClass, label, panelClass = "", testId, children }: {
  button: ReactNode;
  buttonClass: string;
  /** Spoken name, when the button has no text of its own. */
  label?: string;
  panelClass?: string;
  testId?: string;
  children: (close: () => void) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const btn = useRef<HTMLButtonElement>(null);
  const id = useId();
  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", away);
    document.addEventListener("focusin", away);
    return () => {
      document.removeEventListener("pointerdown", away);
      document.removeEventListener("focusin", away);
    };
  }, [open]);
  const close = () => {
    setOpen(false);
    btn.current?.focus();
  };
  return (
    <div
      className="menu"
      ref={root}
      onKeyDown={(e) => {
        if (e.key === "Escape" && open) {
          e.stopPropagation(); // only this panel, not a slide-over around it
          close();
        }
      }}
    >
      <button ref={btn} type="button" className={buttonClass} aria-expanded={open} aria-controls={open ? id : undefined} aria-label={label} title={label} data-testid={testId} onClick={() => setOpen((o) => !o)}>
        {button}
      </button>
      {open && (
        <div className={`menu__panel ${panelClass}`} id={id}>
          {children(close)}
        </div>
      )}
    </div>
  );
}
