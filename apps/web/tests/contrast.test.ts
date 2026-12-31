import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

// WCAG 2.1 AA on the design tokens, both modes (ui-guidelines §2): text ≥ 4.5:1,
// UI components and focus ≥ 3:1. axe re-checks rendered pages in e2e/a11y.spec.ts.
const read = (f: string) => readFileSync(join(__dirname, "..", "src", "theme", f), "utf8");
const TOKENS = read("tokens.css");
const PALETTES = read("palettes.css");

function block(selectorStart: string, css = TOKENS): Record<string, string> {
  const i = css.indexOf(selectorStart);
  if (i < 0) throw new Error(`missing ${selectorStart}`);
  const body = css.slice(css.indexOf("{", i) + 1, css.indexOf("}", i));
  return Object.fromEntries([...body.matchAll(/(--color-[\w-]+):\s*(#[0-9A-Fa-f]{6})/g)].map((m) => [m[1], m[2]]));
}

const MODES = {
  light: block(':root,\n[data-theme="light"]'),
  dark: block('\n[data-theme="dark"] {'),
  darkSystem: block(':root:not([data-theme="light"])'),
};

// Ocean is tokens.css; Lagoon and Lilac override some of its values (palettes.css).
const THEMES: Record<string, typeof MODES> = { ocean: MODES };
for (const p of ["lagoon", "lilac"]) {
  THEMES[p] = {
    light: { ...MODES.light, ...block(`\n[data-palette="${p}"] {`, PALETTES) },
    dark: { ...MODES.dark, ...block(`\n[data-palette="${p}"][data-theme="dark"]`, PALETTES) },
    darkSystem: { ...MODES.darkSystem, ...block(`:root[data-palette="${p}"]:not([data-theme="light"])`, PALETTES) },
  };
}

function lum(hex: string): number {
  const [r, g, b] = [1, 3, 5].map((i) => {
    const c = parseInt(hex.slice(i, i + 2), 16) / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
export function contrast(a: string, b: string): number {
  const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

const TEXT: [string, string][] = [
  ["--color-text", "--color-bg"],
  ["--color-text", "--color-surface"],
  ["--color-text", "--color-surface-2"],
  ["--color-text-muted", "--color-bg"],
  ["--color-text-muted", "--color-surface"],
  ["--color-text-muted", "--color-surface-2"],
  ["--color-accent", "--color-bg"],
  ["--color-accent", "--color-surface"],
  ["--color-accent", "--color-surface-2"],
  ["--color-on-accent", "--color-accent"],
  ["--color-on-accent-soft", "--color-accent-soft"],
  ["--color-text", "--color-accent-soft"], // the call panel's tint
  ["--color-text-muted", "--color-accent-soft"],
  ["--color-warning-fg", "--color-warning-bg"],
  ["--color-fresh-fg", "--color-fresh-soft"], // counts, highlights
  ["--color-text", "--color-fresh-soft"], // the soft gradient of the "next" card
  ["--color-text-muted", "--color-fresh-soft"],
  ["--color-on-accent-soft", "--color-fresh-soft"],
  ["--color-on-accent-soft", "--color-surface"],
  ["--color-warning-fg", "--color-surface"], // field errors
  ["--color-ok-fg", "--color-ok-bg"],
  ["--color-on-redflag", "--color-redflag"],
  ["--color-redflag-fg", "--color-redflag-bg"],
];
const UI: [string, string][] = [
  ["--color-border-control", "--color-bg"],
  ["--color-border-control", "--color-surface"],
  ["--color-border-control", "--color-surface-2"],
  ["--color-accent", "--color-accent-soft"], // orb and focus ring on the tint
  ["--color-accent", "--color-surface"], // focus ring
  ["--color-accent", "--color-bg"], // focus ring on the page
  ["--color-accent", "--color-surface-2"],
  ["--color-accent", "--color-fresh-soft"],
  ["--color-accent", "--color-ok-bg"], // focus ring next to status badges
  ["--color-accent", "--color-warning-bg"],
  ["--color-accent", "--color-redflag-bg"],
  ["--color-redflag", "--color-redflag-bg"], // banner start border
];

describe("token contrast (WCAG 2.1 AA)", () => {
  for (const [theme, modes] of Object.entries(THEMES)) {
    it(`${theme}: the system-dark block equals the manual dark block`, () => {
      expect(modes.darkSystem).toEqual(modes.dark);
    });
    for (const [mode, t] of Object.entries(modes)) {
      for (const [fg, bg] of TEXT) {
        it(`${theme} ${mode}: ${fg} on ${bg} ≥ 4.5`, () => expect(contrast(t[fg], t[bg])).toBeGreaterThanOrEqual(4.5));
      }
      for (const [fg, bg] of UI) {
        it(`${theme} ${mode}: ${fg} vs ${bg} ≥ 3`, () => expect(contrast(t[fg], t[bg])).toBeGreaterThanOrEqual(3));
      }
    }
  }
  it("a theme never changes the status or red-flag colours, and in light mode only the brand colours", () => {
    expect(PALETTES).not.toMatch(/--color-(on-)?redflag|--color-(ok|warning)-/);
    for (const p of ["lagoon", "lilac"]) {
      expect(Object.keys(block(`\n[data-palette="${p}"] {`, PALETTES)).every((k) => /accent|fresh/.test(k))).toBe(true);
    }
  });
  it("matches the reference values in ui-guidelines §2", () => {
    expect(contrast(MODES.light["--color-on-accent"], MODES.light["--color-accent"])).toBeCloseTo(6.2, 0);
    expect(contrast(MODES.dark["--color-on-accent"], MODES.dark["--color-accent"])).toBeCloseTo(7.8, 0);
  });
});
