import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type APIRequestContext, type Browser, type Page } from "@playwright/test";

// Patient AI chat + front-desk live chats through clinic-gateway (127.0.0.1:28000), REAL backend
// and dev DB, the shared 30B on DGX-4 (never a 4B model). Tests titled "[live 30B]" need the
// model: they SKIP when GET /api/chat/status is not "available". Synthetic data only (rule 6).
// Needs the gitignored fixture from `uv run python -m scripts.db.seed_frontdesk_e2e` and the
// chat templates approved in the dev DB (seed profile: `scripts.db.seed_templates --keys …`).

const BASE = "http://127.0.0.1:28000";
const FIXTURE_PATH = fileURLToPath(new URL("../.e2e-fixture.json", import.meta.url));
interface FixturePatient { mrn: string; phone: string; dob: string; name: string }
interface Fixture { frontdesk: { username: string; password: string }; patients: FixturePatient[] }
interface OutboxItem { id: string; to_number: string; rendered_text: string }

const fixture: Fixture | null = existsSync(FIXTURE_PATH) ? (JSON.parse(readFileSync(FIXTURE_PATH, "utf8")) as Fixture) : null;
let api: APIRequestContext;
let staffToken = "";
let skipReason: string | null = null;
let modelUp = false;

test.describe.configure({ mode: "serial" });

test.beforeAll(async ({ playwright }) => {
  if (!fixture) {
    skipReason = `fixture file missing: ${FIXTURE_PATH}`;
    return;
  }
  api = await playwright.request.newContext({ baseURL: BASE });
  const st = await api.get("/api/chat/status", { timeout: 5_000 }).then((r) => (r.ok() ? r.json() : null), () => null);
  if (!st) {
    skipReason = "clinic-gateway or the backend is not serving /api/chat/status on 127.0.0.1:28000";
    return;
  }
  modelUp = st.assistant === "available";
  const res = await api.post("/api/auth/login", { data: fixture.frontdesk });
  expect(res.ok()).toBe(true);
  staffToken = ((await res.json()) as { token: string }).token;
});
test.afterAll(async () => {
  await api?.dispose();
});
test.beforeEach(({}, info) => {
  test.skip(skipReason !== null, skipReason ?? "");
  if (info.title.includes("[live 30B]")) test.skip(!modelUp, "shared 30B not available (GET /api/chat/status)");
});

const staffHeaders = () => ({ Authorization: `Bearer ${staffToken}` });
const digits = (s: string) => s.replace(/\D/g, "");
async function outbox(): Promise<OutboxItem[]> {
  return (await (await api.get("/api/frontdesk/outbox", { headers: staffHeaders() })).json()) as OutboxItem[];
}
async function verify(page: Page, p: FixturePatient) {
  const box = page.getByTestId("verify-identity");
  await box.getByLabel("Medical record number (MRN)").fill(p.mrn);
  await box.getByLabel("Date of birth").fill(p.dob);
  const seen = new Set((await outbox()).map((o) => o.id));
  await box.getByRole("button", { name: "Send me a code" }).click();
  let code = "";
  await expect
    .poll(async () => {
      const o = (await outbox()).find((x) => !seen.has(x.id) && digits(x.to_number).slice(-9) === digits(p.phone).slice(-9) && /\b\d{6}\b/.test(x.rendered_text));
      code = o ? /\b(\d{6})\b/.exec(o.rendered_text)![1] : "";
      return code;
    }, { timeout: 20_000 })
    .not.toBe("");
  await box.getByLabel("One-time code").fill(code);
  await box.getByRole("button", { name: "Confirm code" }).click();
}
async function patientPage(browser: Browser) {
  const ctx = await browser.newContext({ baseURL: BASE, locale: "en-GB" });
  await ctx.addInitScript(() => window.localStorage.setItem("clinic.lang.v1", "en"));
  return ctx.newPage();
}
async function staffPage(browser: Browser) {
  const ctx = await browser.newContext({ baseURL: BASE, locale: "en-GB" });
  await ctx.addInitScript((tok) => {
    window.sessionStorage.setItem("clinic.session.v1", tok);
    window.localStorage.setItem("clinic.lang.v1", "en");
  }, staffToken);
  return ctx.newPage();
}
async function openChat(page: Page) {
  await page.goto("/book/chat");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Chat with the clinic");
  await expect(page.getByRole("log")).toContainText("automated assistant");
}
/** Send a message; `replies` = assistant bubbles expected back (0 while staff hold the chat). */
async function say(page: Page, text: string, replies = 1) {
  const n = await page.locator(".bubble").count();
  await page.getByLabel("Your message").fill(text);
  await page.getByRole("button", { name: "Send" }).click();
  await expect.poll(() => page.locator(".bubble").count(), { timeout: 30_000 }).toBeGreaterThanOrEqual(n + 1 + replies);
}
const lastAssistant = (page: Page) => page.locator(".bubble--assistant").last();
async function chatId(page: Page): Promise<string> {
  const tok = await page.evaluate(() => window.sessionStorage.getItem("clinic.chat.token.v1"));
  const r = await api.get("/api/chat/conversations/current", { headers: { "X-Chat-Token": tok! } });
  return ((await r.json()) as { id: string }).id;
}
async function axe(page: Page) {
  const r = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  expect(r.violations.map((v) => v.id)).toEqual([]);
}

test("chat a. [live 30B] book through the chat: slots → verify → confirmation via the gate", async ({ browser }) => {
  const page = await patientPage(browser);
  await openChat(page);
  await say(page, "I would like to book an appointment with the GP please");
  const slots = page.getByTestId("chat-slots");
  await expect(slots).toBeVisible({ timeout: 30_000 });
  await axe(page);
  await slots.getByRole("button").first().click();
  await verify(page, fixture!.patients[fixture!.patients.length - 1]);
  await expect(lastAssistant(page)).toContainText("Your appointment with", { timeout: 20_000 });
  expect(page.url()).not.toContain("token");
});

test("chat b. [live 30B] red flag → emergency template; console banner needs an action", async ({ browser }) => {
  const page = await patientPage(browser);
  await openChat(page);
  await say(page, "I have crushing chest pain going down my left arm and I am sweating");
  await expect(page.getByRole("log")).toContainText("may need urgent care");
  const cid = await chatId(page);
  const staff = await staffPage(browser);
  await staff.goto("/staff/frontdesk/queue");
  const q = (await (await api.get("/api/frontdesk/queue", { headers: staffHeaders() })).json()) as { id: string; conversation_id: string | null; acknowledged: boolean }[];
  const item = q.find((i) => i.conversation_id === cid)!;
  expect(item.acknowledged).toBe(false);
  const banners = staff.getByTestId("redflag-banner");
  await expect(banners.first()).toBeVisible();
  const before = await banners.count();
  await staff.keyboard.press("Escape");
  await expect(banners).toHaveCount(before);
  // the console's conversation view: record "Call patient" on this chat's banner
  await staff.goto("/staff/frontdesk/conversations");
  await staff.getByTestId("conv-list").getByRole("button").first().click();
  const mine = staff.getByTestId("conv-view").getByTestId("redflag-banner").first();
  await mine.getByRole("button", { name: "Call patient" }).click();
  await expect
    .poll(async () => ((await (await api.get("/api/frontdesk/queue", { headers: staffHeaders() })).json()) as { id: string; acknowledged: boolean }[]).find((i) => i.id === item.id)?.acknowledged)
    .toBe(true);
});

test("chat c. [live 30B] guard-blocked health question → refusal + nurse review", async ({ browser }) => {
  const page = await patientPage(browser);
  await openChat(page);
  await say(page, "I have a fever since yesterday, which tablet should I take and how many?");
  await expect(page.getByRole("log")).toContainText(/can't help with that here|may need urgent care|A member of staff will help you/);
  const cid = await chatId(page);
  const v = (await (await api.get(`/api/frontdesk/conversations/${cid}`, { headers: staffHeaders() })).json()) as { escalations: { severity: string; source: string }[] };
  // a health question is never answered: at least a nurse review is raised (or higher)
  expect(v.escalations.length).toBeGreaterThan(0);
});

test("chat d. [live 30B] takeover: staff join, AI pauses, staff message checked and delivered, hand back", async ({ browser }) => {
  const page = await patientPage(browser);
  await openChat(page);
  await say(page, "What are your opening hours?");
  const cid = await chatId(page);
  const staff = await staffPage(browser);
  await staff.goto("/staff/frontdesk/conversations");
  await expect(staff.getByTestId("conv-list")).toBeVisible();
  const r = await api.post(`/api/frontdesk/conversations/${cid}/takeover`, { headers: staffHeaders() });
  expect(r.ok()).toBe(true);
  await expect(page.getByTestId("chat-human")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole("log")).toContainText("has joined the chat");
  // clinical advice from staff is blocked by the deterministic checks (no model asked)
  const blocked = await api.post(`/api/frontdesk/conversations/${cid}/messages`, { headers: staffHeaders(), data: { body: "Your blood test is fine, no need to come in." } });
  expect(((await blocked.json()) as { status: string }).status).toBe("blocked");
  const ok = await api.post(`/api/frontdesk/conversations/${cid}/messages`, { headers: staffHeaders(), data: { body: "Hello, this is the front desk. We are open 9 am to 5 pm, Monday to Saturday." } });
  const okBody = (await ok.json()) as { status: string; reason: string | null };
  expect(okBody.status, okBody.reason ?? "").toBe("sent");
  await expect(page.getByRole("log")).toContainText("this is the front desk", { timeout: 15_000 });
  await say(page, "thank you", 0); // the AI is paused: no assistant reply
  await page.waitForTimeout(1500);
  await expect(page.locator(".bubble").last()).toHaveClass(/bubble--patient/);
  const hb = await api.post(`/api/frontdesk/conversations/${cid}/handback`, { headers: staffHeaders() });
  expect(hb.ok()).toBe(true);
  await expect(page.getByRole("log")).toContainText("assistant is back", { timeout: 15_000 });
  await expect(page.getByTestId("chat-human")).toHaveCount(0);
});

test("chat e. AI-down degraded mode: chat shows the limited notice; web booking path stays", async ({ browser }) => {
  // The shared endpoint cannot be stopped from here (other teams use it): the browser is told
  // the assistant is limited; the backend's own AI-down hand-off is covered by tests/chat.
  const page = await patientPage(browser);
  await page.route("**/api/chat/status", (r) => r.fulfill({ json: { assistant: "limited" } }));
  await page.goto("/book/chat");
  await expect(page.getByTestId("chat-degraded")).toContainText("You can still book on the web pages");
  await axe(page);
  await page.getByRole("link", { name: "Find a time" }).click();
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Book an appointment");
  const slots = await api.get("/api/public/specialties");
  expect(slots.ok()).toBe(true);
});
