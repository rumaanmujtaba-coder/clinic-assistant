import { useI18n, type Lang } from "../i18n/I18nProvider";
import { THEME_PREFS, useTheme, type ThemePref } from "../theme/ThemeProvider";
import { PALETTES, setPalette, usePalette } from "../theme/palette";
import { Icon } from "./Icon";
import { Popover } from "./Popover";

const THEME_LABEL = { system: "toggle.theme.system", light: "toggle.theme.light", dark: "toggle.theme.dark" } as const;

export function ThemeToggle() {
  const { t } = useI18n();
  const { pref, setPref } = useTheme();
  return (
    <div className="segmented" role="group" aria-label={t("toggle.mode")}>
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

const PALETTE_LABEL = { ocean: "toggle.palette.ocean", lagoon: "toggle.palette.lagoon", lilac: "toggle.palette.lilac", plum: "toggle.palette.plum" } as const;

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

// The colour themes behind a button that says "Theme" (light / dark is the switch beside it in the
// header). Escape or a click outside closes it.
export function ThemeMenu() {
  const { t } = useI18n();
  return (
    <Popover
      buttonClass="menu-btn"
      button={
        <>
          <Icon name="theme" />
          {t("toggle.theme")}
        </>
      }
    >
      {() => (
        <>
          <p className="menu__label">{t("toggle.palette")}</p>
          <PaletteToggle />
        </>
      )}
    </Popover>
  );
}
