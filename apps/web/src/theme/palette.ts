import { useSyncExternalStore } from "react";
import { readPref, writePref } from "../storage";

// Colour theme, remembered per BROWSER (one key, not per user), so it is the same before and after
// sign-in. If storage is blocked the choice still applies until the page is closed, and the default
// is Ocean. Only a colour name is stored.
export type Palette = "ocean" | "lagoon" | "lilac" | "plum";
export const PALETTES: readonly Palette[] = ["ocean", "lagoon", "lilac", "plum"];
export const PALETTE_KEY = "clinic.palette.v1";

export function loadPalette(): Palette {
  const v = readPref(PALETTE_KEY);
  return PALETTES.includes(v as Palette) ? (v as Palette) : "ocean";
}

/** Ocean has no attribute: tokens.css alone is already Ocean. */
export function applyPalette(p: Palette): void {
  const html = document.documentElement;
  if (p === "ocean") html.removeAttribute("data-palette");
  else html.setAttribute("data-palette", p);
}

const current = (): Palette => {
  const v = document.documentElement.getAttribute("data-palette");
  return PALETTES.includes(v as Palette) ? (v as Palette) : "ocean";
};
const listeners = new Set<() => void>();

export function setPalette(p: Palette): void {
  applyPalette(p);
  writePref(PALETTE_KEY, p);
  listeners.forEach((l) => l());
}

export function usePalette(): Palette {
  return useSyncExternalStore((l) => {
    listeners.add(l);
    return () => listeners.delete(l);
  }, current);
}
