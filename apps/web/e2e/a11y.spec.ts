import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

// axe (WCAG 2.0/2.1 A + AA, colour contrast included) on the main pages, both themes, both
// languages, in real Chromium under the production CSP. Every test also fails on any request
// that leaves the app's own origin and on any CSP violation (zero external requests).
type Role = "patient" | "front_desk" | "clinician" | "admin";
const USERS: Record<Role, object> = {
  patient: { id: "00000000-0000-4000-8000-000000000001", username: "patient.syn000001", role: "patient", display_name: "Synthetic Patient" },
  front_desk: { id: "00000000-0000-4000-8000-000000000002", username: "frontdesk", role: "front_desk", display_name: "Front Desk" },
  clinician: { id: "00000000-0000-4000-8000-000000000004", username: "clinician", role: "clinician", display_name: "Clinician" },
  admin: { id: "00000000-0000-4000-8000-000000000005", username: "admin", role: "admin", display_name: "Administrator" },
};

const PAGES: { name: string; path: string; role: Role | null; heading: RegExp }[] = [
  { name: "login", path: "/login", role: null, heading: /Sign in|سائن ان/ },
  { name: "patient chat", path: "/patient/chat", role: "patient", heading: /Chat with the clinic|کلینک سے چیٹ/ },
  { name: "patient booking", path: "/patient/booking", role: "patient", heading: /Book an appointment|اپائنٹمنٹ بک/ },
  { name: "front desk", path: "/staff/frontdesk/queue", role: "front_desk", heading: /Live queue|لائیو قطار/ },
  { name: "clinician", path: "/staff/clinician/reviews", role: "clinician", heading: /Review queue|جائزے کی قطار/ },
  { name: "admin", path: "/staff/admin/health", role: "admin", heading: /Service health|سروس کی صحت/ },
  { name: "component gallery", path: "/staff/components", role: "admin", heading: /Component gallery|اجزاء کی گیلری/ },
];

async function guard(page: Page) {
  const external: string[] = [];
  const csp: string[] = [];
  page.on("request", (r) => {
    if (!r.url().startsWith("http://127.0.0.1:4173/")) external.push(r.url());
  });
  page.on("console", (m) => {
    if (/Content Security Policy|Refused to/i.test(m.text())) csp.push(m.text());
  });
  return { external, csp };
}

async function prepare(page: Page, role: Role | null, lang: "en" | "ur") {
  await page.route("**/api/auth/me", (route) => {
    const tok = route.request().headers()["authorization"]?.replace("Bearer tok-", "") as Role | undefined;
    return tok && USERS[tok] ? route.fulfill({ json: USERS[tok] }) : route.fulfill({ status: 401, json: {} });
  });
  await page.addInitScript(
    ([r, l]) => {
      if (r) window.sessionStorage.setItem("clinic.session.v1", `tok-${r}`);
      window.localStorage.setItem("clinic.lang.v1", l as string);
    },
    [role, lang],
  );
}

for (const theme of ["light", "dark"] as const) {
  for (const lang of ["en", "ur"] as const) {
    for (const p of PAGES) {
      test(`axe: ${p.name} (${theme}, ${lang})`, async ({ page }) => {
        const seen = await guard(page);
        await page.emulateMedia({ colorScheme: theme });
        await prepare(page, p.role, lang);
        await page.goto(p.path);
        await expect(page.getByRole("heading", { level: 1 })).toHaveText(p.heading);
        await page.evaluate(() => document.fonts.ready);
        expect(await page.evaluate(() => document.documentElement.dir)).toBe(lang === "ur" ? "rtl" : "ltr");
        const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
        const summary = results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).slice(0, 5).join(" | ")}`);
        expect(summary).toEqual([]);
        expect(seen.external).toEqual([]);
        expect(seen.csp).toEqual([]);
      });
    }
  }
}

test("manual theme toggle overrides the system preference and is remembered", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await prepare(page, "admin", "en");
  await page.goto("/staff/admin/health");
  await page.getByRole("button", { name: "Dark" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  const bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  expect(bg).toBe("rgb(12, 17, 22)"); // --color-bg dark #0C1116
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
});

test("Urdu renders in Noto Nastaliq Urdu (self-hosted) with RTL layout", async ({ page }) => {
  const seen = await guard(page);
  await prepare(page, "patient", "ur");
  await page.goto("/patient/chat");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(/کلینک سے چیٹ/);
  // The font file is fetched from our own origin (the request guard below proves it).
  await page.waitForFunction(
    () => [...document.fonts].some((f) => f.family.replace(/"/g, "") === "Noto Nastaliq Urdu" && f.status === "loaded"),
    undefined,
    { timeout: 5000 },
  );
  expect(await page.evaluate(() => getComputedStyle(document.body).fontFamily)).toMatch(/^"?Noto Nastaliq Urdu/);
  // Mirrored layout: the disclosure bar's "talk to a person" button sits on the left in RTL.
  const box = await page.getByRole("button", { name: "کسی انسان سے بات کریں" }).boundingBox();
  expect(box!.x).toBeLessThan(400);
  expect(seen.external).toEqual([]);
});

test("prefers-reduced-motion sets every transition to 0", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await prepare(page, "admin", "en");
  await page.goto("/staff/components");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Component gallery");
  const durations = await page.evaluate(() =>
    [...document.querySelectorAll(".btn, .card--interactive, .btn__spinner")].map((e) => {
      const s = getComputedStyle(e);
      return [s.transitionDuration, s.animationDuration];
    }),
  );
  expect(durations.length).toBeGreaterThan(5);
  for (const [t, a] of durations) {
    expect(t.split(",").every((d) => parseFloat(d) === 0)).toBe(true);
    expect(parseFloat(a)).toBe(0);
  }
});

test("red-flag banner in the gallery cannot be closed with Escape", async ({ page }) => {
  await prepare(page, "clinician", "en");
  await page.goto("/staff/components");
  const banners = page.getByRole("alert");
  await expect(banners).toHaveCount(4); // one per gallery frame (2 themes × 2 languages)
  await page.keyboard.press("Escape");
  await expect(banners).toHaveCount(4);
});
