import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type APIRequestContext, type Browser, type Page } from "@playwright/test";

// REAL flows through clinic-gateway (127.0.0.1:28000) against the live backend: web booking,
// identity verification, reschedule, waitlist offer, lockout, and front-desk booking.
// Skips when the gateway or /api/public/status is down, or when the gitignored fixture file
// written by the backend seed script is missing. Synthetic data only (CLAUDE.md rule 6).
// One-time codes are read from the MOCK SMS outbox as the front desk (no real SMS exists).

const BASE = "http://127.0.0.1:28000";
const FIXTURE_PATH = fileURLToPath(new URL("../.e2e-fixture.json", import.meta.url));

interface FixturePatient {
  mrn: string;
  phone: string;
  dob: string;
  name: string;
}
interface Fixture {
  frontdesk: { username: string; password: string };
  patients: FixturePatient[];
  specialty: string;
  /** Dedicated synthetic provider with open slots on `date` (avoids older dev-DB waitlist entries). */
  provider_id: string;
  provider_name: string;
  date: string;
}
interface OutboxItem {
  id: string;
  to_number: string;
  template_key: string;
  rendered_text: string;
  created_at: string;
}

const fixture: Fixture | null = existsSync(FIXTURE_PATH) ? (JSON.parse(readFileSync(FIXTURE_PATH, "utf8")) as Fixture) : null;
let api: APIRequestContext;
let staffToken = "";
let skipReason: string | null = null;

test.describe.configure({ mode: "serial" });

test.beforeAll(async ({ playwright }) => {
  if (!fixture) {
    skipReason = `fixture file missing: ${FIXTURE_PATH}`;
    return;
  }
  api = await playwright.request.newContext({ baseURL: BASE });
  const up = await api.get("/api/public/status", { timeout: 3_000 }).then((r) => r.ok(), () => false);
  if (!up) {
    skipReason = "clinic-gateway or the backend is not serving /api/public/status on 127.0.0.1:28000";
    return;
  }
  const res = await api.post("/api/auth/login", { data: fixture.frontdesk });
  expect(res.ok(), "front-desk login for reading the mock outbox").toBe(true);
  staffToken = ((await res.json()) as { token: string }).token;
});

test.afterAll(async () => {
  await api?.dispose();
});

test.beforeEach(() => {
  test.skip(skipReason !== null, skipReason ?? "");
});

function fx(): Fixture {
  return fixture!;
}
/** Patient by index (the seed writes 6); falls back to an earlier one if the fixture has fewer. */
function patient(i: number, fallback: number): FixturePatient {
  const ps = fx().patients;
  return ps[i] ?? ps[fallback];
}

const digits = (s: string) => s.replace(/\D/g, "");
const samePhone = (a: string, b: string) => digits(a).slice(-9) === digits(b).slice(-9);

async function outbox(): Promise<OutboxItem[]> {
  const r = await api.get("/api/frontdesk/outbox", { headers: { Authorization: `Bearer ${staffToken}` } });
  expect(r.ok()).toBe(true);
  return (await r.json()) as OutboxItem[];
}
async function outboxIds(): Promise<Set<string>> {
  return new Set((await outbox()).map((o) => o.id));
}
/** New outbox entries (not in `seen`) to this phone, newest first; waits until `pred` matches one. */
async function waitForSms(phone: string, seen: Set<string>, pred: (o: OutboxItem) => boolean = () => true): Promise<OutboxItem> {
  let found: OutboxItem | undefined;
  await expect
    .poll(
      async () => {
        found = (await outbox()).find((o) => !seen.has(o.id) && samePhone(o.to_number, phone) && pred(o));
        return Boolean(found);
      },
      { timeout: 20_000, intervals: [250, 500, 1000] },
    )
    .toBe(true);
  return found!;
}
async function waitForOtp(phone: string, seen: Set<string>): Promise<string> {
  const sms = await waitForSms(phone, seen, (o) => /\b\d{6}\b/.test(o.rendered_text));
  return /\b(\d{6})\b/.exec(sms.rendered_text)![1];
}
const wrongCode = (code: string) => String((Number(code) + 1) % 1_000_000).padStart(6, "0");

function guard(page: Page) {
  const external: string[] = [];
  const refused: string[] = [];
  page.on("request", (r) => {
    if (!r.url().startsWith(`${BASE}/`)) external.push(r.url());
  });
  page.on("console", (m) => {
    if (/Refused|Content Security Policy/i.test(m.text())) refused.push(m.text());
  });
  return { external, refused };
}
async function axe(page: Page, label: string) {
  await expect(page.getByText(/^Loading…$/)).toHaveCount(0);
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  const summary = results.violations.map((v) => `${label} ${v.id}: ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(" | ")}`);
  expect(summary).toEqual([]);
}

/** Fill the verification form (MRN + DOB), read the code from the mock outbox, confirm. */
async function verify(page: Page, p: FixturePatient) {
  const box = page.getByTestId("verify-identity");
  await box.getByLabel("Medical record number (MRN)").fill(p.mrn);
  await box.getByLabel("Date of birth").fill(p.dob);
  const seen = await outboxIds();
  await box.getByRole("button", { name: "Send me a code" }).click();
  await expect(box.getByText("If the details match our records, we sent a code to the registered phone.")).toBeVisible();
  const code = await waitForOtp(p.phone, seen);
  await box.getByLabel("One-time code").fill(code);
  await box.getByRole("button", { name: "Confirm code" }).click();
  await expect(box).toHaveCount(0);
}

async function openBook(page: Page) {
  await page.goto("/book");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Book an appointment");
  // The deployment reports assistant "limited": the degraded banner must be on every patient page.
  await expect(page.getByTestId("degraded-banner")).toContainText("Booking on this page still works.");
  await page.getByLabel("Specialty").selectOption(fx().specialty);
  await page.getByLabel("Doctor (optional)").selectOption(fx().provider_id);
  await page.getByLabel("Day", { exact: true }).fill(fx().date);
  await expect(page.getByTestId("slot").first()).toContainText(fx().provider_name);
}

/** Book the first open slot on the fixture day (verifying first when asked). */
async function bookFirstSlot(page: Page, p: FixturePatient, verifyFirst: boolean) {
  await openBook(page);
  const slot = page.getByTestId("slot").first();
  await slot.getByRole("button").click();
  if (verifyFirst) await verify(page, p);
  await page.getByRole("button", { name: "Confirm booking" }).click();
  await expect(page.getByTestId("booking-result")).toContainText("Appointment booked");
}

async function newPage(browser: Browser) {
  const ctx = await browser.newContext({ baseURL: BASE, locale: "en-GB" });
  await ctx.addInitScript(() => window.localStorage.setItem("clinic.lang.v1", "en"));
  return ctx.newPage();
}

function dateForms(day: string): RegExp {
  const [y, m, d] = day.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  const long = dt.toLocaleString("en-GB", { month: "long", timeZone: "UTC" });
  const short = dt.toLocaleString("en-GB", { month: "short", timeZone: "UTC" });
  const dd = String(d).padStart(2, "0");
  const mm = String(m).padStart(2, "0");
  return new RegExp(`${day}|${dd}/${mm}/${y}|${d}/${m}/${y}|\\b0?${d}\\s+(${long}|${short})|(${long}|${short})\\s+0?${d}\\b`, "i");
}

test("a. verify identity → book a slot → confirmation SMS in the outbox", async ({ browser }) => {
  const p = patient(0, 0);
  const page = await newPage(browser);
  const seen = guard(page);
  await openBook(page);
  await axe(page, "/book");
  await page.getByTestId("slot").first().getByRole("button").click();
  await axe(page, "/book (verify)");
  await verify(page, p);
  const before = await outboxIds(); // after the OTP SMS: only the confirmation is new now
  await page.getByRole("button", { name: "Confirm booking" }).click();
  await expect(page.getByTestId("booking-result")).toContainText("Appointment booked");
  await axe(page, "/book (booked)");
  const sms = await waitForSms(p.phone, before);
  expect(sms.rendered_text).toMatch(dateForms(fx().date));
  expect(await page.evaluate(() => JSON.stringify({ ...window.localStorage }))).not.toMatch(/session/i);
  expect(page.url()).not.toMatch(/token|session/i);
  expect(seen.external).toEqual([]);
  expect(seen.refused).toEqual([]);
  await page.context().close();
});

test("b. reschedule an appointment", async ({ browser }) => {
  const p = patient(1, 1);
  const page = await newPage(browser);
  await bookFirstSlot(page, p, true);
  await page.goto("/book/appointments");
  const appt = page.getByTestId("appointment").filter({ has: page.getByRole("button", { name: "Change time" }) }).first();
  const oldWhen = (await appt.locator(".appt__when").innerText()).trim();
  await appt.getByRole("button", { name: "Change time" }).click();
  await expect(appt.getByTestId("slot").first()).toBeVisible();
  await axe(page, "/book/appointments (reschedule)");
  await appt.getByTestId("slot").first().getByRole("button").click();
  await expect(page.getByTestId("booking-result")).toContainText("Appointment changed");
  const booked = page.getByTestId("appointment").filter({ hasText: "Booked" });
  await expect(booked.first()).toBeVisible();
  const whens = await booked.locator(".appt__when").allInnerTexts();
  expect(whens.map((w) => w.trim())).not.toContain(oldWhen);
  await page.context().close();
});

test("c. waitlist: B joins; A books then cancels; B gets an offer (SMS too) and accepts", async ({ browser }) => {
  const b = patient(2, 2);
  const a = patient(3, 3);

  const pageB = await newPage(browser);
  await pageB.goto("/book/waitlist");
  await verify(pageB, b);
  await expect(pageB.getByTestId("degraded-banner")).toBeVisible();
  await pageB.getByLabel("Specialty").selectOption(fx().specialty);
  await pageB.getByLabel("Doctor (optional)").selectOption(fx().provider_id); // join by provider
  await pageB.getByLabel("Earliest day").fill(fx().date);
  await pageB.getByLabel("Latest day").fill(fx().date);
  await pageB.getByRole("button", { name: "Join the waitlist" }).click();
  await expect(pageB.getByText("You are on the waitlist.")).toBeVisible();
  await axe(pageB, "/book/waitlist");

  const pageA = await newPage(browser);
  await bookFirstSlot(pageA, a, true);
  await pageA.goto("/book/appointments");
  // Anchor on the card's provider + status (the Cancel button itself is replaced by the confirmation).
  const apptA = pageA.getByTestId("appointment").filter({ hasText: fx().provider_name }).filter({ hasText: "Booked" }).first();
  const seen = await outboxIds();
  await apptA.getByRole("button", { name: "Cancel appointment" }).click();
  await apptA.getByRole("button", { name: "Yes, cancel it" }).click();
  await expect(pageA.getByTestId("booking-result")).toContainText("Appointment cancelled");
  await pageA.context().close();

  await waitForSms(b.phone, seen);
  await expect
    .poll(
      async () => {
        await pageB.reload();
        await expect(pageB.getByRole("heading", { level: 1 })).toHaveText("Waitlist");
        await expect(pageB.getByText(/^Loading…$/)).toHaveCount(0);
        return pageB.getByTestId("offer").count();
      },
      { timeout: 20_000, intervals: [500, 1000, 2000] },
    )
    .toBeGreaterThan(0);
  await axe(pageB, "/book/waitlist (offer)");
  await pageB.getByTestId("offer").first().getByRole("button", { name: "Accept this time" }).click();
  await expect(pageB.getByTestId("booking-result")).toContainText("Appointment booked");
  await pageB.goto("/book/appointments");
  await expect(pageB.getByTestId("appointment").filter({ hasText: "Booked" }).first()).toBeVisible();
  await axe(pageB, "/book/appointments");
  await pageB.context().close();
});

test("d. lockout: three wrong codes → locked message with the clinic phone", async ({ browser }) => {
  const p = patient(4, 0); // locks this identifier for 15 min: runs after the flows above
  const page = await newPage(browser);
  await page.goto("/book/appointments");
  await expect(page.getByTestId("degraded-banner")).toBeVisible();
  const box = page.getByTestId("verify-identity");
  await box.getByLabel("Medical record number (MRN)").fill(p.mrn);
  await box.getByLabel("Date of birth").fill(p.dob);
  let seen = await outboxIds();
  await box.getByRole("button", { name: "Send me a code" }).click();
  for (let attempt = 1; attempt <= 3; attempt++) {
    const code = await waitForOtp(p.phone, seen);
    await box.getByLabel("One-time code").fill(wrongCode(code));
    await box.getByRole("button", { name: "Confirm code" }).click();
    if (attempt < 3) {
      await expect(box.getByText("That code is not right")).toBeVisible();
      seen = await outboxIds();
      // The wrong code is invalid: ask for a new one on the SAME verification (failures add up).
      await box.getByRole("button", { name: "Send a new code" }).click();
    }
  }
  await expect(box.getByText("Too many attempts")).toBeVisible();
  await expect(box).toContainText("The front desk will help you.");
  await expect(box).toContainText(/Clinic phone:|Please call the clinic front desk/);
  await axe(page, "/book/appointments (locked)");
  await page.context().close();
});

test("e. front desk signs in through the UI and books for a patient on the schedule", async ({ browser }) => {
  const p = patient(5, 1);
  const page = await newPage(browser);
  const seen = guard(page);
  await page.goto("/login");
  await page.getByLabel("Username").fill(fx().frontdesk.username);
  await page.getByLabel("Password").fill(fx().frontdesk.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/staff\/frontdesk\/queue$/);
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Live queue");
  await axe(page, "queue");

  for (const [path, heading] of [
    ["waitlist", "Waitlist"],
    ["outbox", "SMS outbox (mock)"],
    ["messages", "Messages to patients"],
  ] as const) {
    await page.getByRole("navigation").getByRole("link", { name: heading === "Messages to patients" ? "Messages" : heading }).click();
    await expect(page).toHaveURL(new RegExp(`/staff/frontdesk/${path}$`));
    await expect(page.getByRole("heading", { level: 1 })).toHaveText(heading);
    await axe(page, path);
  }

  await page.getByRole("navigation").getByRole("link", { name: "Schedule" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Schedule");
  await page.getByLabel("Day", { exact: true }).fill(fx().date);
  const provSection = page.locator("section").filter({ has: page.getByRole("heading", { name: new RegExp(fx().provider_name) }) });
  const choose = provSection.getByRole("button", { name: /^Choose .+ with .+$/ }).first();
  await expect(choose).toBeVisible();
  await axe(page, "schedule");
  await page.getByLabel("Find a patient").fill(p.mrn);
  await page.getByRole("button", { name: "Search", exact: true }).click();
  await page.getByTestId("patient-hit").filter({ hasText: p.mrn }).first().click();
  await expect(page.getByTestId("selected-patient")).toContainText(p.mrn);
  await choose.click();
  await page.getByRole("button", { name: "Book appointment" }).click();
  await expect(page.getByTestId("fd-notice")).toContainText("Appointment booked");
  await expect(page.locator("table").filter({ hasText: p.mrn }).first()).toBeVisible();
  expect(seen.external).toEqual([]);
  expect(seen.refused).toEqual([]);
  await page.context().close();
});
