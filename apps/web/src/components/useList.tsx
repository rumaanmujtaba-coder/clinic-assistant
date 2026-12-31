import { useState, type ReactNode } from "react";
import { useI18n } from "../i18n/I18nProvider";
import { Button } from "./Button";
import { Icon } from "./Icon";
import { Select } from "./Field";
import { RedFlagCount } from "./StatusBadge";
import { todayLocal } from "../format";

export interface ListFilter<T> {
  key: string;
  label: string;
  /** This row's value; null = the row has none. */
  get: (row: T) => string | null;
  /** The value in words. */
  name: (value: string) => string;
}
export interface ListSort<T> {
  key: string;
  label: string;
  /** None = the order the server sent. The first entry is the default. */
  cmp?: (a: T, b: T) => number;
}

const digits = (s: string) => s.replace(/\D/g, "");

/** Every word must be in the text; a phone number may be typed with or without spaces. */
export function matches(text: string, q: string): boolean {
  const low = text.toLowerCase();
  const query = q.trim().toLowerCase();
  if (/^[+\d\s()-]+$/.test(query) && digits(query).length >= 3 && digits(low).includes(digits(query))) return true;
  return query.split(/\s+/).every((w) => low.includes(w));
}

const CHIPS = 5; // more choices than this become a drop-down

/** Search, filters and sorting over a list that is already loaded; they apply at once and ask the
 * server for nothing. The toolbar always says how many of how many are shown, so a filter can never
 * make rows disappear unnoticed. */
export function useList<T>(rows: T[] | null, { text, filters = [], sorts = [], searchLabel, extra, quick = {}, startQuick = null }: {
  text: (row: T) => string;
  filters?: ListFilter<T>[];
  sorts?: ListSort<T>[];
  searchLabel?: string;
  extra?: ReactNode;
  /** Filters set by the figures at the top of the page (StatRow); one at a time. */
  quick?: Record<string, (row: T) => boolean>;
  startQuick?: string | null;
}): { shown: T[]; toolbar: ReactNode; nothing: ReactNode; /** For a StatRow item: is it on, and turn it on or off. */ pick: (key: string) => { pressed: boolean; onClick: () => void } } {
  const { t } = useI18n();
  const [q, setQ] = useState("");
  const [vals, setVals] = useState<Record<string, string>>({});
  const [sort, setSort] = useState("");
  const [quickOn, setQuick] = useState<string | null>(startQuick);
  const all = rows ?? [];
  const cmp = (sorts.find((s) => s.key === sort) ?? sorts[0])?.cmp;
  const kept = all.filter((r) => matches(text(r), q) && (!quickOn || !quick[quickOn] || quick[quickOn](r)) && filters.every((f) => !vals[f.key] || f.get(r) === vals[f.key]));
  const shown = cmp ? [...kept].sort(cmp) : kept;
  const active = quickOn !== null || q.trim() !== "" || Object.values(vals).some(Boolean);
  const clear = () => {
    setQ("");
    setVals({});
    setQuick(null);
  };
  const label = searchLabel ?? t("list.search");

  const choices = filters.map((f) => {
    const seen = [...new Set(all.map(f.get).filter((v): v is string => v !== null))];
    const cur = vals[f.key] ?? "";
    if (cur && !seen.includes(cur)) seen.push(cur); // a chosen filter never goes out of sight
    return { f, cur, options: seen };
  });

  const toolbar = (
    <div className="toolbar" role="search" aria-label={label}>
      <div className="toolbar__row">
        <div className="toolbar__search">
          <Icon name="search" />
          <input type="search" className="input" aria-label={label} placeholder={label} value={q} maxLength={100} onChange={(e) => setQ(e.target.value)} data-testid="list-search" />
        </div>
        {sorts.length > 1 && <Select label={t("list.sort")} value={sort || sorts[0].key} onChange={(e) => setSort(e.target.value)} options={sorts.map((s) => ({ value: s.key, label: s.label }))} />}
        {choices.filter((c) => c.options.length > CHIPS).map(({ f, cur, options }) => (
          <Select key={f.key} label={f.label} value={cur} onChange={(e) => setVals((v) => ({ ...v, [f.key]: e.target.value }))} options={[{ value: "", label: t("list.all") }, ...options.map((o) => ({ value: o, label: f.name(o) }))]} />
        ))}
        {extra}
      </div>
      {choices.filter((c) => c.options.length <= CHIPS && (c.options.length > 1 || c.cur)).map(({ f, cur, options }) => (
        <div key={f.key} className="chip-filter" role="group" aria-label={f.label}>
          <span className="chip-filter__name" aria-hidden="true">{f.label}</span>
          {["", ...options].map((o) => (
            <button key={o} type="button" className="chip" aria-pressed={cur === o} onClick={() => setVals((v) => ({ ...v, [f.key]: o }))}>
              {o === "" ? t("list.all") : f.name(o)}
            </button>
          ))}
        </div>
      ))}
      <p className="toolbar__count">
        <span role="status" data-testid="list-count">{active ? t("list.countOf", { n: shown.length, total: all.length }) : t("list.count", { n: all.length })}</span>
        {active && (
          <Button variant="ghost" onClick={clear}>{t("esc.filter.clear")}</Button>
        )}
      </p>
    </div>
  );
  const pick = (key: string) => ({ pressed: quickOn === key, onClick: () => setQuick((on) => (on === key ? null : key)) });
  return { pick, shown, toolbar: all.length > 0 || active ? toolbar : null, nothing: <p className="empty-state">{t("list.nothing")}</p> };
}

/** Consecutive or scattered rows under one heading each, groups in the order of their first row
 * (or of `order`). The order inside a group is kept. */
export function groupBy<T>(rows: T[], key: (row: T) => string, order?: readonly string[]): [string, T[]][] {
  const by = new Map<string, T[]>();
  for (const r of rows) by.set(key(r), [...(by.get(key(r)) ?? []), r]);
  const out = [...by];
  const rank = (k: string) => (order!.includes(k) ? order!.indexOf(k) : order!.length);
  return order ? out.sort((a, b) => rank(a[0]) - rank(b[0])) : out;
}

/** "New today" / "Older", each in the caller's order. Both are always open. */
export function byAge<T>(rows: T[], at: (row: T) => string): ["new" | "old", T[]][] {
  const today = todayLocal();
  return groupBy(rows, (r) => (todayLocal(new Date(at(r))) >= today ? "new" : "old"), ["new", "old"]) as ["new" | "old", T[]][];
}

/** `flags`: how many open red flags are in this group. */
export function Group({ title, n, flags = 0, children }: { title: ReactNode; n: number; flags?: number; children: ReactNode }) {
  return (
    <section className="list-group">
      <h2 className="list-group__title">
        {title} <span className="list-group__n">{n}</span>{flags > 0 && <> <RedFlagCount n={flags} /></>}
      </h2>
      {children}
    </section>
  );
}
