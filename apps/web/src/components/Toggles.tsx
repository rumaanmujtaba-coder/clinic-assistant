import { useEffect, useId, useRef, useState } from "react";
import { useI18n, type Lang } from "../i18n/I18nProvider";
import { THEME_PREFS, useTheme, type ThemePref } from "../theme/ThemeProvider";
import { PALETTES, setPalette, usePalette } from "../theme/palette";
import { Icon } from "./Icon";

const THEME_LABEL = { system: "toggle.theme.system", light: "toggle.theme.light", dark: "toggle.theme.dark" } as const;

export function ThemeToggle() {
  const { t } = useI18n();
  const { pref, setPref } = useTheme();
  return (
    <div className="segmented" role="group" aria-label={t("toggle.theme")}>
      {THEME_PREFS.map((p: ThemePref) => (
        <button key={p} type="button" aria-pressed={pref === p} onClick={() => setPref(p)}>
          {t(THEME_LABEL[p])}
        </button>
      ))}
    </div>
  );
}

// Language names are shown in their own language and script (اردو / English).
const LANGS: { code: Lang; label: "lang.en" | "lang.ur" }[] = [
  { code: "en", label: "lang.en" },
  { code: "ur", label: "lang.ur" },
];

export function LanguageToggle() {
  const { t, lang, setLang } = useI18n();
  return (
    <div className="segmented" role="group" aria-label={t("toggle.language")}>
      {LANGS.map((l) => (
        <button key={l.code} type="button" lang={l.code} aria-pressed={lang === l.code} onClick={() => setLang(l.code)}>
          {t(l.label)}
        </button>
      ))}
    </div>
  );
}

const PALETTE_LABEL = { ocean: "toggle.palette.ocean", lagoon: "toggle.palette.lagoon", lilac: "toggle.palette.lilac" } as const;

export function PaletteToggle() {
  const { t } = useI18n();
  const palette = usePalette();
  return (
    <div className="palette-choice" role="group" aria-label={t("toggle.palette")}>
      {PALETTES.map((p) => (
        <button key={p} type="button" className="chip" aria-pressed={palette === p} onClick={() => setPalette(p)}>
          {/* data-theme + data-palette give this dot that theme's own colours */}
          <span className="swatch" data-theme="light" data-palette={p} aria-hidden="true" />
          {t(PALETTE_LABEL[p])}
        </button>
      ))}
    </div>
  );
}

// Light / dark and the colour theme behind one button. Escape or a click outside closes it.
export function ThemeMenu() {
  const { t } = useI18n();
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
  return (
    <div
      className="menu"
      ref={root}
      onKeyDown={(e) => {
        if (e.key === "Escape" && open) {
          setOpen(false);
          btn.current?.focus();
        }
      }}
    >
      <button ref={btn} type="button" className="icon-btn" aria-expanded={open} aria-controls={open ? id : undefined} aria-label={t("toggle.theme")} title={t("toggle.theme")} onClick={() => setOpen((o) => !o)}>
        <Icon name="theme" />
      </button>
      {open && (
        <div className="menu__panel stack" id={id}>
          <ThemeToggle />
          <div>
            <p className="menu__label">{t("toggle.palette")}</p>
            <PaletteToggle />
          </div>
        </div>
      )}
    </div>
  );
}
