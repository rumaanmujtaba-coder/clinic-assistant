import { useMemo, useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from "react";
import { useI18n } from "../i18n/I18nProvider";

export interface Column<Row> {
  key: string;
  header: string;
  render: (row: Row) => ReactNode;
  sortValue?: (row: Row) => string | number;
}

// Dense, sortable; rows are focusable and move with ArrowUp/ArrowDown. When the table has less room
// than its columns need, each row becomes a card with its column names (components.css), so no column
// is ever cut off. The explicit roles keep it a table for screen readers in that layout too.
export function Table<Row>({ caption, columns, rows, rowKey, onRowActivate }: {
  caption: string;
  columns: Column<Row>[];
  rows: Row[];
  rowKey: (row: Row) => string;
  onRowActivate?: (row: Row) => void;
}) {
  const { t } = useI18n();
  const [sort, setSort] = useState<{ key: string; dir: "ascending" | "descending" } | null>(null);
  const bodyRef = useRef<HTMLTableSectionElement>(null);

  const sorted = useMemo(() => {
    if (!sort) return rows;
    const col = columns.find((c) => c.key === sort.key);
    if (!col?.sortValue) return rows;
    const sv = col.sortValue;
    const out = [...rows].sort((a, b) => (sv(a) < sv(b) ? -1 : sv(a) > sv(b) ? 1 : 0));
    return sort.dir === "ascending" ? out : out.reverse();
  }, [rows, columns, sort]);

  // A click on the row does what Enter does; its own links and buttons, and selecting text, stay as they are.
  function onClick(e: MouseEvent<HTMLTableRowElement>, row: Row) {
    if (!onRowActivate || (e.target as HTMLElement).closest("a, button, input, select, textarea, label") || window.getSelection()?.toString()) return;
    onRowActivate(row);
  }

  function onKey(e: KeyboardEvent<HTMLTableRowElement>, row: Row) {
    const tr = e.currentTarget;
    if (e.key === "ArrowDown") {
      (tr.nextElementSibling as HTMLElement | null)?.focus();
      e.preventDefault();
    } else if (e.key === "ArrowUp") {
      (tr.previousElementSibling as HTMLElement | null)?.focus();
      e.preventDefault();
    } else if (e.key === "Enter" && onRowActivate) {
      onRowActivate(row);
    }
  }

  return (
    <div className="table-wrap" tabIndex={0} role="region" aria-label={caption}>
      <table className="table" role="table" data-size={columns.length <= 3 ? "s" : columns.length <= 5 ? "m" : "l"}>
        <caption className="visually-hidden">{caption}</caption>
        <thead role="rowgroup">
          <tr role="row">
            {columns.map((c) => (
              <th key={c.key} scope="col" role="columnheader" aria-sort={sort?.key === c.key ? sort.dir : undefined}>
                {c.sortValue ? (
                  <button
                    type="button"
                    className="table__sort"
                    aria-label={t("table.sortBy", { column: c.header })}
                    onClick={() =>
                      setSort((s) => ({ key: c.key, dir: s?.key === c.key && s.dir === "ascending" ? "descending" : "ascending" }))
                    }
                  >
                    {c.header}
                    <span aria-hidden="true">{sort?.key === c.key ? (sort.dir === "ascending" ? "▲" : "▼") : "↕"}</span>
                  </button>
                ) : (
                  c.header
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody ref={bodyRef} role="rowgroup">
          {sorted.map((row) => (
            <tr key={rowKey(row)} role="row" className={onRowActivate && "table__row--open"} onClick={(e) => onClick(e, row)} tabIndex={-1} onKeyDown={(e) => onKey(e, row)} onFocus={(e) => e.currentTarget.setAttribute("tabindex", "0")} onBlur={(e) => e.currentTarget.setAttribute("tabindex", "-1")}>
              {columns.map((c) => (
                <td key={c.key} role="cell" data-label={c.header}>
                  {c.render(row)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
