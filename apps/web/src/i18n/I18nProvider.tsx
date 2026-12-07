import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import en from "./en.json";
import ur from "./ur.json";
import { readPref, writePref } from "../storage";

// All UI strings live in en.json / ur.json (tests/i18n.test.ts checks the key sets match and
// that every t() key used in src/ exists). Urdu forms need a native-speaker check (ADR 0019).
export type Lang = "en" | "ur";
export type MessageKey = keyof typeof en;
export const MESSAGES: Record<Lang, Record<MessageKey, string>> = { en, ur };
export const LANG_KEY = "clinic.lang.v1";

export function translate(lang: Lang, key: MessageKey, vars?: Record<string, string | number>): string {
  const template = MESSAGES[lang][key] ?? MESSAGES.en[key] ?? key;
  if (!vars) return template;
  return template.replace(/\{(\w+)\}/g, (m, name: string) => (name in vars ? String(vars[name]) : m));
}

export function isMessageKey(key: string): key is MessageKey {
  return Object.prototype.hasOwnProperty.call(MESSAGES.en, key);
}

/** Translate a key built at runtime (e.g. "specialty." + code); unknown keys show the fallback. */
export function translateOr(lang: Lang, key: string, fallback: string, vars?: Record<string, string | number>): string {
  return isMessageKey(key) ? translate(lang, key, vars) : fallback;
}

export function applyLang(lang: Lang): void {
  const html = document.documentElement;
  html.lang = lang;
  html.dir = lang === "ur" ? "rtl" : "ltr";
}

interface I18nValue {
  lang: Lang;
  dir: "ltr" | "rtl";
  setLang: (lang: Lang) => void;
  t: (key: MessageKey, vars?: Record<string, string | number>) => string;
  tOr: (key: string, fallback: string) => string;
}

const I18nContext = createContext<I18nValue | null>(null);

function initialLang(): Lang {
  return readPref(LANG_KEY) === "ur" ? "ur" : "en";
}

export function I18nProvider({ children, lang: forced }: { children: ReactNode; lang?: Lang }) {
  const [lang, setLangState] = useState<Lang>(() => forced ?? initialLang());

  useEffect(() => {
    if (!forced) applyLang(lang);
  }, [lang, forced]);

  const setLang = useCallback(
    (next: Lang) => {
      setLangState(next);
      if (!forced) writePref(LANG_KEY, next);
    },
    [forced],
  );

  const value = useMemo<I18nValue>(
    () => ({
      lang,
      dir: lang === "ur" ? "rtl" : "ltr",
      setLang,
      t: (key, vars) => translate(lang, key, vars),
      tOr: (key, fallback) => translateOr(lang, key, fallback),
    }),
    [lang, setLang],
  );
  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nValue {
  const v = useContext(I18nContext);
  if (!v) throw new Error("useI18n outside I18nProvider");
  return v;
}
