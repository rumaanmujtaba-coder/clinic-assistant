import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import en from "../src/i18n/en.json";
import ur from "../src/i18n/ur.json";
import { mockBackend, renderApp, signInAs } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

const SRC = join(__dirname, "..", "src");
function files(dir: string): string[] {
  return readdirSync(dir).flatMap((f) => {
    const p = join(dir, f);
    return statSync(p).isDirectory() ? files(p) : [p];
  });
}
const placeholders = (s: string) => [...s.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();

describe("translation files", () => {
  it("English and Urdu have the same keys, all non-empty", () => {
    expect(Object.keys(ur).sort()).toEqual(Object.keys(en).sort());
    for (const [k, v] of Object.entries({ ...en, ...ur })) expect(v.trim(), k).not.toBe("");
  });

  it("placeholders match between languages", () => {
    for (const k of Object.keys(en) as (keyof typeof en)[]) expect(placeholders(ur[k]), k).toEqual(placeholders(en[k]));
  });

  it("every t('…') key used in src/ exists", () => {
    const used = new Set<string>();
    for (const f of files(SRC).filter((f) => /\.tsx?$/.test(f))) {
      for (const m of readFileSync(f, "utf8").matchAll(/\bt\(\s*"([\w.]+)"/g)) used.add(m[1]);
    }
    expect(used.size).toBeGreaterThan(20);
    for (const k of used) expect(Object.keys(en), k).toContain(k);
  });

  it("no hard-coded UI text in JSX (all strings come from the translation files)", () => {
    const offenders: string[] = [];
    for (const f of files(SRC).filter((f) => f.endsWith(".tsx"))) {
      const src = readFileSync(f, "utf8");
      // Text nodes right after a JSX tag that contain letters (Latin or Arabic script).
      // A TS generic (useState<T>(…), Promise<T>) is followed by code, not by text and "<".
      const jsxText = /<\/?[A-Za-z][\w.]*(?:\s[^<>]*?)?>([^<>{}\n]*[A-Za-z؀-ۿ][^<>{}\n]*)</g;
      for (const m of src.matchAll(jsxText)) {
        if (/[;=()?]/.test(m[1])) continue; // code (comparisons, calls, ternaries), not text
        offenders.push(`${f.replace(SRC, "src")}: ${m[1].trim()}`);
      }
    }
    expect(offenders).toEqual([]);
  });
});

describe("language switch", () => {
  it("Urdu sets lang=ur and dir=rtl on <html>, translates the UI, and is remembered", async () => {
    mockBackend();
    signInAs("patient");
    renderApp("/patient/chat");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "اردو" }));
    expect(document.documentElement.lang).toBe("ur");
    expect(document.documentElement.dir).toBe("rtl");
    expect(screen.getByTestId("ai-disclosure").textContent).toContain(ur["disclosure.text"]);
    expect(window.localStorage.getItem("clinic.lang.v1")).toBe("ur");
    await user.click(screen.getByRole("button", { name: "English" }));
    await waitFor(() => expect(document.documentElement.dir).toBe("ltr"));
  });
});
