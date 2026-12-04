import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { readPref, writePref } from "../storage";

// Theme preference: "system" follows prefers-color-scheme; "light"/"dark" set data-theme on
// <html>, which overrides it (ui-guidelines §2). Remembered per user: the storage key includes
// the signed-in user's id ("anon" before sign-in). Server-side storage of staff preferences is
// deferred (ADR 0019 §4).
export type ThemePref = "system" | "light" | "dark";
export const THEME_PREFS: readonly ThemePref[] = ["system", "light", "dark"];

export function themeKey(userId: string | null): string {
  return `clinic.theme.v1.${userId ?? "anon"}`;
}

export function loadThemePref(userId: string | null): ThemePref {
  const v = readPref(themeKey(userId));
  return v === "light" || v === "dark" || v === "system" ? v : "system";
}

export function applyTheme(pref: ThemePref): void {
  const html = document.documentElement;
  if (pref === "system") html.removeAttribute("data-theme");
  else html.setAttribute("data-theme", pref);
}

interface ThemeValue {
  pref: ThemePref;
  setPref: (p: ThemePref) => void;
}

const ThemeContext = createContext<ThemeValue | null>(null);

export function ThemeProvider({ userId, children }: { userId: string | null; children: ReactNode }) {
  const [pref, setPrefState] = useState<ThemePref>(() => loadThemePref(userId));

  // A different user signs in on the same browser: load that user's own preference.
  useEffect(() => {
    setPrefState(loadThemePref(userId));
  }, [userId]);

  useEffect(() => {
    applyTheme(pref);
  }, [pref]);

  const setPref = useCallback(
    (p: ThemePref) => {
      setPrefState(p);
      writePref(themeKey(userId), p);
    },
    [userId],
  );

  const value = useMemo(() => ({ pref, setPref }), [pref, setPref]);
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme(): ThemeValue {
  const v = useContext(ThemeContext);
  if (!v) throw new Error("useTheme outside ThemeProvider");
  return v;
}
