import { useId, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import { useI18n } from "../i18n/I18nProvider";
import type { Tone } from "./StatusBadge";

export interface RecordColumn<Row> {
  key: string;
  /** Name of this piece for screen readers (the column header). */
  header: string;
  /** 1 = the main line, 2 = the details under it, "end" = the actions. */
  line: 1 | 2 | "end";
  render: (row: Row) => ReactNode;
}

// Rows as cards: a main line, a quieter line of details, the actions at the end. For screen readers
// it is still a table with named columns. Clicking a row, or Enter on it, opens its details; links,
// buttons and forms inside keep working on their own. The order is always the caller's.
export function RecordList<Row>({ caption, columns, rows, rowKey, onOpen, selected, testId, tone }: {
  caption: string;
  columns: RecordColumn<Row>[];
  rows: Row[];
  rowKey: (row: Row) => string;
  onOpen?: (row: Row) => void;
  selected?: string | null;
  testId?: string;
  /** The stripe at the start of each card (its severity). */
  tone?: (row: Row) => Tone;
}) {
  const { t } = useI18n();
  const hint = useId();
  const at = (line: RecordColumn<Row>["line"]) => columns.filter((c) => c.line === line);
  const [one, two, end] = [at(1), at(2), at("end")];

  function onClick(e: MouseEvent<HTMLDivElement>, row: Row) {
    if ((e.target as HTMLElement).closest("a, button, input, select, textarea, label, form") || window.getSelection()?.toString()) return;
    onOpen?.(row);
  }
  function onKey(e: KeyboardEvent<HTMLDivElement>, row: Row) {
    if (e.target !== e.currentTarget) return;
    const to = e.key === "ArrowDown" ? e.currentTarget.nextElementSibling : e.key === "ArrowUp" ? e.currentTarget.previousElementSibling : null;
    if (to instanceof HTMLElement && to.tabIndex >= 0) {
      e.preventDefault();
      to.focus();
    } else if (e.key === "Enter") onOpen?.(row);
  }
  const cells = (cols: RecordColumn<Row>[], row: Row) =>
    cols.map((c) => (
      <div key={c.key} role="cell" className="rec__cell" data-label={c.header}>
        {c.render(row)}
      </div>
    ));

  return (
    <div className="records">
      {onOpen && <p className="visually-hidden" id={hint}>{t("list.openHint")}</p>}
      <div role="table" aria-label={caption} aria-describedby={onOpen ? hint : undefined} data-testid={testId}>
        <div role="row" className="visually-hidden">
          {[...one, ...two, ...end].map((c) => (
            <span key={c.key} role="columnheader">{c.header}</span>
          ))}
        </div>
        {rows.map((row) => {
          const key = rowKey(row);
          return (
            <div
              key={key}
              role="row"
              className={`rec${onOpen ? " rec--open" : ""}`}
              data-tone={tone?.(row)}
              aria-current={selected === key || undefined}
              tabIndex={onOpen ? 0 : undefined}
              onClick={onOpen && ((e) => onClick(e, row))}
              onKeyDown={onOpen && ((e) => onKey(e, row))}
            >
              <div className="rec__body" role="presentation">
                <div className="rec__main" role="presentation">{cells(one, row)}</div>
                {two.length > 0 && <div className="rec__meta" role="presentation">{cells(two, row)}</div>}
              </div>
              {end.length > 0 && <div className="rec__end" role="presentation">{cells(end, row)}</div>}
            </div>
          );
        })}
      </div>
    </div>
  );
}
