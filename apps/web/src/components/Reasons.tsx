import { Fragment, useEffect, useId, useRef, useState } from "react";
import { useI18n } from "../i18n/I18nProvider";
import { Icon } from "./Icon";
import { mergeReasons, reasonText, type Reason } from "../reasons";

// Plain words for a code, with a small "i" after them; the raw code is a small tooltip on hover, keyboard focus or tap, for
// staff who need it. Escape hides the tooltip, never the reason. It is placed in the window
// (position: fixed), so a panel cannot cut it off, and follows its text when the page scrolls (Tab
// to a code further down scrolls the page).
export function CodeTip({ text, codes }: Reason) {
  const id = useId();
  const ref = useRef<HTMLSpanElement>(null);
  const [at, setAt] = useState<{ left: number; top: number } | null>(null);
  const show = () => {
    const b = ref.current!.getBoundingClientRect();
    if (b.bottom < 0 || b.top > window.innerHeight) return setAt(null);
    setAt({ left: Math.max(8, Math.min(b.left, window.innerWidth - 296)), top: b.bottom });
  };
  const hide = () => setAt(null);
  const open = at !== null;
  useEffect(() => {
    if (!open) return;
    const key = (e: KeyboardEvent) => e.key === "Escape" && setAt(null);
    document.addEventListener("keydown", key);
    window.addEventListener("scroll", show, true);
    return () => {
      document.removeEventListener("keydown", key);
      window.removeEventListener("scroll", show, true);
    };
  }, [open]);
  return (
    <span ref={ref} className="reason" tabIndex={0} aria-describedby={id} onMouseEnter={show} onMouseLeave={hide} onFocus={show} onBlur={hide}>
      {text}
      <span className="reason__i" aria-hidden="true"><Icon name="info" size={14} /></span>
      <code id={id} role="tooltip" dir="ltr" className="reason__code" hidden={!open} style={at ?? undefined}>{codes.join(", ")}</code>
    </span>
  );
}

function List({ items }: { items: Reason[] }) {
  const { lang } = useI18n();
  return items.map((r, i) => (
    <Fragment key={r.text}>
      {i > 0 && (lang === "ur" ? "، " : ", ")}
      <CodeTip {...r} />
    </Fragment>
  ));
}

/** `also`: reasons that only need review, named as such. One that says the same as a main reason is
 * not repeated; its code joins that reason's tooltip. */
export function Reasons({ codes, also = [] }: { codes: readonly string[]; also?: readonly string[] }) {
  const { t } = useI18n();
  const mainText = new Set(codes.map((c) => reasonText(c, t)));
  const same = also.filter((c) => mainText.has(reasonText(c, t)));
  const rest = mergeReasons(also.filter((c) => !same.includes(c)), t);
  const [before, after] = t("fd.review.also", { reasons: "\n" }).split("\n");
  return (
    <span className="reasons">
      <List items={mergeReasons([...codes, ...same], t)} />
      {rest.length > 0 && (
        <>
          {" · "}
          {before}
          <List items={rest} />
          {after}
        </>
      )}
    </span>
  );
}
