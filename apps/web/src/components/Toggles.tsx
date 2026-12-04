import { useI18n, type Lang } from "../i18n/I18nProvider";
import { THEME_PREFS, useTheme, type ThemePref } from "../theme/ThemeProvider";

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
