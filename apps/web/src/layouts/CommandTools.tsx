import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { useNavigate } from "react-router";
import { Icon, type IconName } from "../components/Icon";
import { useI18n } from "../i18n/I18nProvider";
import { readPref, writePref } from "../storage";

export interface Command { to: string; label: string; icon: IconName }
export const KEYS_KEY = "clinic.keys.v1"; // this browser: "off" = the one-key shortcut "?" is off

/** Native modal dialog: focus stays inside, Escape closes, focus returns to where it was. */
function Sheet({ label, className, onClose, children }: { label: string; className: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current!;
    if (typeof d.showModal === "function") d.showModal();
    else d.setAttribute("open", ""); // jsdom
  }, []);
  return (
    <dialog ref={ref} className={className} aria-label={label} onClose={onClose} onClick={(e) => e.target === ref.current && onClose()}>
      {children}
    </dialog>
  );
}

function PaletteDialog({ commands, patientLookup, onClose }: { commands: Command[]; patientLookup: boolean; onClose: () => void }) {
  const { t } = useI18n();
  const navigate = useNavigate();
  const [q, setQ] = useState("");
  const [at, setAt] = useState(0);
  const id = useId();
  const text = q.trim();
  const hits: Command[] = commands.filter((c) => c.label.toLowerCase().includes(text.toLowerCase()));
  // The existing patient lookup (front desk only); it searches, and is audited, on its own page.
  if (patientLookup && text.length >= 2) hits.push({ to: `/staff/frontdesk/patients?q=${encodeURIComponent(text)}`, label: t("cmd.lookup", { q: text }), icon: "person" });
  const cur = Math.min(at, hits.length - 1);
  const go = (c: Command | undefined) => {
    if (!c) return;
    onClose();
    void navigate(c.to);
  };
  return (
    <Sheet label={t("cmd.title")} className="sheet cmd" onClose={onClose}>
      <div className="cmd__box">
        <Icon name="search" />
        <input
          className="cmd__input"
          type="text"
          role="combobox"
          autoFocus
          aria-label={t(patientLookup ? "cmd.hintLookup" : "cmd.hint")}
          placeholder={t(patientLookup ? "cmd.hintLookup" : "cmd.hint")}
          aria-expanded="true"
          aria-controls={id}
          aria-activedescendant={hits.length ? `${id}-${cur}` : undefined}
          autoComplete="off"
          value={q}
          onChange={(e) => {
            setQ(e.target.value);
            setAt(0);
          }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown" || e.key === "ArrowUp") {
              e.preventDefault();
              if (hits.length) setAt((cur + (e.key === "ArrowDown" ? 1 : hits.length - 1)) % hits.length);
            } else if (e.key === "Enter") {
              e.preventDefault();
              go(hits[cur]);
            } else if (e.key === "Escape") onClose();
          }}
        />
      </div>
      <ul className="cmd__list" role="listbox" id={id} aria-label={t("cmd.title")}>
        {hits.map((c, i) => (
          <li key={c.to} id={`${id}-${i}`} role="option" aria-selected={i === cur} onClick={() => go(c)} onPointerMove={() => setAt(i)}>
            <Icon name={c.icon} />
            <span dir="auto">{c.label}</span>
          </li>
        ))}
      </ul>
      <p className="muted cmd__none" role="status">{hits.length === 0 ? t("cmd.none") : ""}</p>
    </Sheet>
  );
}

function HelpDialog({ keysOn, setKeysOn, onClose }: { keysOn: boolean; setKeysOn: (on: boolean) => void; onClose: () => void }) {
  const { t } = useI18n();
  const rows: [string, string][] = [
    ["Ctrl K / ⌘ K", t("keys.palette")],
    ["?", t("keys.help")],
    ["Tab", t("keys.tab")],
    ["↑ ↓", t("keys.rows")],
    ["Enter", t("keys.enter")],
    ["Esc", t("keys.escape")],
  ];
  return (
    <Sheet label={t("keys.title")} className="sheet stack" onClose={onClose}>
      <h2>{t("keys.title")}</h2>
      <dl className="keys">
        {rows.map(([k, v]) => (
          <div key={k}>
            <dt><kbd dir="ltr">{k}</kbd></dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
      <label className="switch-row">
        <input type="checkbox" className="switch" checked={keysOn} onChange={(e) => setKeysOn(e.target.checked)} />
        {t("keys.single")}
      </label>
      <button type="button" className="btn btn--secondary" onClick={onClose}>{t("common.close")}</button>
    </Sheet>
  );
}

// Staff: "Go to" (Ctrl/Cmd+K) and the keyboard help ("?"). They only open pages that are already in
// this person's menu; nothing here acts on data.
export function CommandTools({ commands, patientLookup }: { commands: Command[]; patientLookup: boolean }) {
  const { t } = useI18n();
  const [open, setOpen] = useState<"cmd" | "keys" | null>(null);
  const [keysOn, setKeysOnState] = useState(() => readPref(KEYS_KEY) !== "off");
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen("cmd");
      } else if (e.key === "?" && keysOn && !(e.target as HTMLElement).closest?.("input, textarea, select, [contenteditable], dialog")) {
        e.preventDefault();
        setOpen("keys");
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [keysOn]);
  return (
    <>
      <button type="button" className="search-btn" onClick={() => setOpen("cmd")}>
        <Icon name="search" />
        <span>{t("cmd.open")}</span>
        <kbd aria-hidden="true" dir="ltr">{"Ctrl K"}</kbd>
      </button>
      <button type="button" className="icon-btn" aria-label={t("keys.title")} title={t("keys.title")} onClick={() => setOpen("keys")}>
        <Icon name="help" />
      </button>
      {open === "cmd" && <PaletteDialog commands={commands} patientLookup={patientLookup} onClose={() => setOpen(null)} />}
      {open === "keys" && (
        <HelpDialog
          keysOn={keysOn}
          setKeysOn={(on) => {
            setKeysOnState(on);
            writePref(KEYS_KEY, on ? "on" : "off");
          }}
          onClose={() => setOpen(null)}
        />
      )}
    </>
  );
}
