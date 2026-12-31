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
  return Object.fromEntries([...body.matchAll(/(--color-[\w-]+):\s*(#[0-9A-Fa-f]{6}|var\(--color-[\w-]+\))/g)].map((m) => [m[1], m[2]]));
}
/** `var(--color-x)` becomes the value of x in the same theme and mode. */
function resolve(b: Record<string, string>): Record<string, string> {
  const val = (v: string): string => (v.startsWith("var(") ? val(b[v.slice(4, -1)]) : v);
  return Object.fromEntries(Object.entries(b).map(([k, v]) => [k, val(v)]));
}

const MODES = {
  light: block(':root,\n[data-theme="light"]'),
  dark: block('\n[data-theme="dark"] {'),
  darkSystem: block(':root:not([data-theme="light"])'),
};

// Ocean is tokens.css; Lagoon, Lilac and Plum override some of its values (palettes.css).
const THEMES: Record<string, typeof MODES> = { ocean: MODES };
for (const p of ["lagoon", "lilac", "plum"]) {
  THEMES[p] = {
    light: { ...MODES.light, ...block(`\n[data-palette="${p}"] {`, PALETTES) },
    dark: { ...MODES.dark, ...block(`\n[data-palette="${p}"][data-theme="dark"]`, PALETTES) },
    darkSystem: { ...MODES.darkSystem, ...block(`:root[data-palette="${p}"]:not([data-theme="light"])`, PALETTES) },
  };
}

for (const modes of Object.values(THEMES)) for (const m of ["light", "dark", "darkSystem"] as const) modes[m] = resolve(modes[m]);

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

/** CIEDE2000 between two colours, as seen with normal, red-blind or green-blind sight (Machado 2009).
 * 10 is "similar at a glance"; 30 and more is "a different colour". */
const EYE = {
  normal: [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
  protan: [[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216], [-0.003882, -0.048116, 1.051998]],
  deutan: [[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413], [-0.01182, 0.04294, 0.968881]],
};
function lab(hex: string, eye: keyof typeof EYE): [number, number, number] {
  const c = [1, 3, 5].map((i) => {
    const v = parseInt(hex.slice(i, i + 2), 16) / 255;
    return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
  });
  const [r, g, b] = EYE[eye].map((m) => Math.min(1, Math.max(0, m[0] * c[0] + m[1] * c[1] + m[2] * c[2])));
  const f = (v: number) => (v > 0.008856 ? Math.cbrt(v) : 7.787 * v + 16 / 116);
  const [x, y, z] = [f((0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047), f(0.2126 * r + 0.7152 * g + 0.0722 * b), f((0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883)];
  return [116 * y - 16, 500 * (x - y), 200 * (y - z)];
}
function colourDistance(one: string, two: string, eye: keyof typeof EYE): number {
  const [[l1, a1, b1], [l2, a2, b2]] = [lab(one, eye), lab(two, eye)];
  const rad = Math.PI / 180;
  const p7 = (v: number) => Math.sqrt(v ** 7 / (v ** 7 + 25 ** 7));
  const g = 1 + 0.5 * (1 - p7((Math.hypot(a1, b1) + Math.hypot(a2, b2)) / 2));
  const [c1, c2] = [Math.hypot(a1 * g, b1), Math.hypot(a2 * g, b2)];
  const [h1, h2] = [Math.atan2(b1, a1 * g) / rad, Math.atan2(b2, a2 * g) / rad].map((h) => (h + 360) % 360);
  const dh = ((h2 - h1 + 540) % 360) - 180;
  const dH = 2 * Math.sqrt(c1 * c2) * Math.sin((dh / 2) * rad);
  const [lm, cm, hm] = [(l1 + l2) / 2, (c1 + c2) / 2, (h1 + dh / 2 + 360) % 360];
  const T = 1 - 0.17 * Math.cos((hm - 30) * rad) + 0.24 * Math.cos(2 * hm * rad) + 0.32 * Math.cos((3 * hm + 6) * rad) - 0.2 * Math.cos((4 * hm - 63) * rad);
  const sl = 1 + (0.015 * (lm - 50) ** 2) / Math.sqrt(20 + (lm - 50) ** 2);
  const [sc, sh] = [1 + 0.045 * cm, 1 + 0.015 * cm * T];
  const rt = -Math.sin(60 * Math.exp(-(((hm - 275) / 25) ** 2)) * rad) * 2 * p7(cm);
  return Math.sqrt(((l2 - l1) / sl) ** 2 + ((c2 - c1) / sc) ** 2 + (dH / sh) ** 2 + rt * ((c2 - c1) / sc) * (dH / sh));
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
  ["--color-on-cta", "--color-cta"], // main buttons, pressed chips
  ["--color-on-cta-soft", "--color-cta-soft"], // selected
  ["--color-text", "--color-cta-soft"],
  ["--color-text-muted", "--color-cta-soft"],
  ["--color-accent", "--color-cta-soft"], // a link in a selected row
  ["--color-count-fg", "--color-count-bg"],
  ["--color-nav-fg", "--color-nav-bg"],
  ["--color-text", "--color-divider"], // never grey on grey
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
  ["--color-cta", "--color-surface"], // the edge of a control
  ["--color-cta", "--color-bg"],
  ["--color-cta", "--color-surface-2"],
  ["--color-warning-fg", "--color-surface"], // severity stripes
  ["--color-redflag", "--color-surface"],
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
  it("Plum's pop accent is far from red, amber and green, also for colour-blind eyes, and only in Plum", () => {
    for (const mode of ["light", "dark"] as const) {
      const t = THEMES.plum[mode];
      for (const status of ["--color-redflag", "--color-warning-fg", "--color-ok-fg"]) {
        for (const eye of ["normal", "protan", "deutan"] as const) {
          expect(colourDistance(t["--color-cta"], t[status], eye), `${mode} ${status} ${eye}`).toBeGreaterThanOrEqual(30);
        }
      }
    }
    // What this rules out: the tangerine first asked for, next to the dark mode's red flag.
    expect(colourDistance("#F97316", MODES.dark["--color-redflag"], "deutan")).toBeLessThan(10);
    for (const p of ["ocean", "lagoon", "lilac"]) for (const m of ["light", "dark"] as const) expect(THEMES[p][m]["--color-cta"]).toBe(THEMES[p][m]["--color-accent"]);
  });
  it("matches the reference values in ui-guidelines §2", () => {
    expect(contrast(MODES.light["--color-on-accent"], MODES.light["--color-accent"])).toBeCloseTo(6.2, 0);
    expect(contrast(MODES.dark["--color-on-accent"], MODES.dark["--color-accent"])).toBeCloseTo(7.8, 0);
  });
});
