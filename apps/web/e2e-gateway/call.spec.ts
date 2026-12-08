import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { chromium, expect, test, type APIRequestContext, type Browser, type Page } from "@playwright/test";

// The browser phone at /call through clinic-gateway (127.0.0.1:28000) with a FAKE MICROPHONE
// (Chromium --use-file-for-fake-audio-capture), the REAL clinic-voice / clinic-asr / clinic-tts /
// backend and dev DB (Phase 7 part 2 item 12, ADR 0026). The microphone plays TTS-GENERATED TEST
// AUDIO (eval/voice/make_test_audio.py): functional tests only, never accuracy claims.
// "[live 30B]" tests need the shared 30B (GET /api/chat/status) and SKIP when it is down.
// "[asr down]" runs only with CALL_ASR_DOWN=1 while clinic-asr is stopped (see PROGRESS.md).
// Synthetic data only (rule 6). Never a 4B model.

const BASE = "http://127.0.0.1:28000";
const AUDIO = fileURLToPath(new URL("./audio/", import.meta.url));
const FIXTURE_PATH = fileURLToPath(new URL("../.e2e-fixture.json", import.meta.url));
interface FixturePatient { mrn: string; phone: string; dob: string; name: string }
interface Fixture { frontdesk: { username: string; password: string }; patients: FixturePatient[] }
interface Msg { id: number; role: string; text: string; template_key: string | null }
interface Esc { severity: string; open: boolean }
interface ConvView { id: string; mode: string; channel: string; messages: Msg[]; escalations: Esc[] }
interface ConvSummary { id: string; channel?: string; created_at: string }
interface OutboxItem { id: string; to_number: string; rendered_text: string; template_key?: string }

const fixture: Fixture | null = existsSync(FIXTURE_PATH) ? (JSON.parse(readFileSync(FIXTURE_PATH, "utf8")) as Fixture) : null;
let api: APIRequestContext;
let staffToken = "";
let skipReason: string | null = null;
let modelUp = false;
const browsers: Browser[] = [];

test.describe.configure({ mode: "serial" });
test.setTimeout(150_000);

test.beforeAll(async ({ playwright }) => {
  if (!fixture) {
    skipReason = `fixture file missing: ${FIXTURE_PATH}`;
    return;
  }
  if (!existsSync(`${AUDIO}silence.wav`)) {
    skipReason = "test audio missing: run `uv run python -m eval.voice.make_test_audio`";
    return;
  }
  api = await playwright.request.newContext({ baseURL: BASE });
  const health = await api.get("/voice/health", { timeout: 5_000 }).then((r) => (r.ok() ? r.json() : null), () => null);
  const st = await api.get("/api/chat/status", { timeout: 5_000 }).then((r) => (r.ok() ? r.json() : null), () => null);
  if (!health || !st) {
    skipReason = "clinic-gateway / clinic-voice / backend not serving on 127.0.0.1:28000";
    return;
  }
  modelUp = st.assistant === "available";
  const res = await api.post("/api/auth/login", { data: fixture.frontdesk });
  expect(res.ok()).toBe(true);
  staffToken = ((await res.json()) as { token: string }).token;
});
test.afterAll(async () => {
  for (const b of browsers) await b.close();
  await api?.dispose();
});
test.beforeEach(({}, info) => {
  test.skip(skipReason !== null, skipReason ?? "");
  if (info.title.includes("[live 30B]")) test.skip(!modelUp, "shared 30B not available (GET /api/chat/status)");
  const asrDown = process.env.CALL_ASR_DOWN === "1";
  test.skip(info.title.includes("[asr down]") !== asrDown, asrDown ? "CALL_ASR_DOWN=1: only the ASR-down test" : "needs CALL_ASR_DOWN=1 with clinic-asr stopped");
});

const hs = () => ({ Authorization: `Bearer ${staffToken}` });

/** A page whose microphone plays `clip` (looped by Chromium: each clip ends in a long silence). */
async function phone(clip: string): Promise<Page> {
  const b = await chromium.launch({
    args: ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", `--use-file-for-fake-audio-capture=${AUDIO}${clip}.wav`, "--autoplay-policy=no-user-gesture-required"],
  });
  browsers.push(b);
  const ctx = await b.newContext({ baseURL: BASE, permissions: ["microphone"] });
  const page = await ctx.newPage();
  await page.goto("/call");
  return page;
}

async function start(page: Page): Promise<string> {
  const before = new Set(((await (await api.get("/api/frontdesk/conversations", { headers: hs() })).json()) as ConvSummary[]).map((c) => c.id));
  await page.getByTestId("call-start").click();
  // the call is a conversation on the console: find the new voice one
  let id = "";
  await expect
    .poll(async () => {
      const list = (await (await api.get("/api/frontdesk/conversations", { headers: hs() })).json()) as ConvSummary[];
      id = list.find((c) => c.channel === "voice" && !before.has(c.id))?.id ?? "";
      return id;
    }, { timeout: 20_000 })
    .not.toBe("");
  return id;
}

async function view(id: string): Promise<ConvView> {
  return (await (await api.get(`/api/frontdesk/conversations/${id}`, { headers: hs() })).json()) as ConvView;
}
const keys = (v: ConvView) => v.messages.map((m) => m.template_key).filter(Boolean) as string[];
async function waitKey(id: string, key: string, timeout = 60_000) {
  await expect.poll(async () => keys(await view(id)), { timeout }).toContain(key);
}
test("spoken red flag on a partial -> emergency audio, page alert and console escalation", async () => {
  const page = await phone("red_flag");
  const id = await start(page);
  await expect(page.getByTestId("call-emergency")).toBeVisible({ timeout: 45_000 });
  await waitKey(id, "safety.emergency_advice");
  const v = await view(id);
  expect(v.escalations.some((e) => e.severity === "emergency" && e.open)).toBe(true);
  // the emergency is SPOKEN (audio streamed while the page says "speaking")
  await expect(page.getByTestId("call-status")).toContainText(/speaking/i, { timeout: 10_000 });
  await page.getByTestId("call-hangup").click();
});

test("barge-in: speaking during the disclosure stops playback and the call listens", async () => {
  type Metrics = { calls: { barge_in_ms?: number[] }[] };
  const last = async () => {
    const calls = ((await (await api.get("/voice/metrics")).json()) as Metrics).calls;
    return { n: calls.length, bargeIn: (calls[calls.length - 1]?.barge_in_ms ?? []).length };
  };
  const page = await phone("barge_in");
  await start(page);
  await expect(page.getByTestId("call-status")).toContainText(/speaking/i, { timeout: 15_000 });
  // the clip speaks 4-8 s in, while the long disclosure still plays -> stop -> listening
  await page.waitForTimeout(9_000);
  await expect(page.getByTestId("call-status")).toContainText(/listening/i, { timeout: 10_000 });
  await page.getByTestId("call-hangup").click();
  // the metrics entry appended when THIS call ended records a barge-in (stop latency)
  await expect.poll(async () => (await last()).bargeIn, { timeout: 10_000 }).toBeGreaterThan(0);
});

test("declined consent: no transcript, keypad menu offered, key 1 -> callback queue, key 0 -> staff", async () => {
  const page = await phone("decline");
  const id = await start(page);
  await expect(page.getByTestId("call-status")).toContainText(/front desk/i, { timeout: 45_000 });
  await waitKey(id, "voice.consent_declined");
  await waitKey(id, "voice.keypad_menu");
  await page.getByRole("button", { name: /^1$|key 1/i }).first().click();
  await waitKey(id, "voice.keypad_callback");
  await page.getByRole("button", { name: /staff|^0$/i }).first().click();
  await waitKey(id, "voice.transfer");
  const v = await view(id);
  expect(v.messages.filter((m) => m.role === "patient")).toEqual([]); // nothing transcribed
  await page.getByTestId("call-hangup").click();
});

test("consent by key, then the caller chooses the keypad menu (no speech used)", async () => {
  const page = await phone("silence");
  const id = await start(page);
  await page.getByRole("button", { name: /key 1|^1$/i }).first().click();
  await waitKey(id, "voice.menu");
  await page.getByTestId("call-keypad-menu").click();
  await waitKey(id, "voice.keypad_menu");
  await page.getByRole("button", { name: /key 2|^2$/i }).first().click();
  await waitKey(id, "voice.keypad_callback");
  await page.getByTestId("call-hangup").click();
});

test("[asr down] keypad fallback when ASR is unavailable: consent by key, menu, callback, staff", async () => {
  const page = await phone("silence");
  const id = await start(page);
  await expect(page.getByTestId("call-fallback")).toBeVisible({ timeout: 20_000 });
  await page.getByRole("button", { name: /key 1|^1$/i }).first().click();
  await waitKey(id, "voice.keypad_menu");
  await page.getByRole("button", { name: /key 1|^1$/i }).first().click();
  await waitKey(id, "voice.keypad_callback");
  await page.getByRole("button", { name: /staff|^0$/i }).first().click();
  await waitKey(id, "voice.transfer");
  await page.getByTestId("call-hangup").click();
});

test("[live 30B] spoken booking: identity required before PHI, then booked by voice", async () => {
  const p = fixture!.patients[fixture!.patients.length - 1];
  const page = await phone("booking");
  const id = await start(page);
  await page.getByRole("button", { name: /key 1|^1$/i }).first().click(); // consent (English)
  await waitKey(id, "voice.slot_offered", 90_000); // the SPOKEN request -> one free time read out
  await page.getByRole("button", { name: /key 1|^1$/i }).first().click(); // "press 1 or say yes"
  await waitKey(id, "voice.identity_ask_id", 60_000);
  // nothing PHI-bearing was said before identity
  expect(keys(await view(id))).not.toContain("booking.appointment_confirmed");
  await page.getByTestId("call-digits").fill(p.phone.replace(/\D/g, ""));
  await page.getByTestId("call-digits-send").click();
  await waitKey(id, "voice.identity_ask_dob");
  const [y, m, d] = p.dob.split("-");
  const seen = new Set(((await (await api.get("/api/frontdesk/outbox", { headers: hs() })).json()) as OutboxItem[]).map((o) => o.id));
  await page.getByTestId("call-digits").fill(`${d}${m}${y}`);
  await page.getByTestId("call-digits-send").click();
  await waitKey(id, "voice.identity_ask_code");
  let code = "";
  await expect
    .poll(async () => {
      const box = (await (await api.get("/api/frontdesk/outbox", { headers: hs() })).json()) as OutboxItem[];
      const sms = box.find((o) => !seen.has(o.id) && o.to_number === p.phone && /\b\d{6}\b/.test(o.rendered_text));
      code = sms?.rendered_text.match(/\b(\d{6})\b/)?.[1] ?? "";
      return code;
    }, { timeout: 20_000 })
    .not.toBe("");
  await page.getByTestId("call-digits").fill(code);
  await page.getByTestId("call-digits-send").click();
  await waitKey(id, "voice.identity_verified");
  await waitKey(id, "booking.appointment_confirmed");
  const v = await view(id);
  // identifiers and the code never enter the transcript
  const said = v.messages.filter((x) => x.role === "patient").map((x) => x.text).join(" ");
  expect(said).not.toContain(code);
  expect(said).not.toContain(p.phone.replace(/\D/g, ""));
  await page.getByTestId("call-hangup").click();
});

test("[live 30B] staff takeover: live transcript, staff text spoken, hand-back blocked while the emergency is open", async () => {
  const page = await phone("red_flag");
  const id = await start(page);
  await waitKey(id, "safety.emergency_advice", 45_000);
  const t = await api.post(`/api/frontdesk/conversations/${id}/takeover`, { headers: hs() });
  expect(t.ok()).toBe(true);
  await waitKey(id, "voice.staff_joined");
  await expect(page.getByTestId("call-status")).toContainText(/staff/i, { timeout: 15_000 });
  const r = await api.post(`/api/frontdesk/conversations/${id}/messages`, { headers: hs(), data: { body: "Please stay on the line, a nurse is coming to the phone." } });
  expect(((await r.json()) as { status: string }).status).toBe("sent");
  await expect(page.getByTestId("call-status")).toContainText(/speaking/i, { timeout: 15_000 });
  const hb = await api.post(`/api/frontdesk/conversations/${id}/handback`, { headers: hs() });
  expect(hb.status()).toBe(409);
  expect(((await hb.json()) as { detail: string }).detail).toBe("emergency_open");
  expect((await view(id)).mode).toBe("human");
  await page.getByTestId("call-hangup").click();
});
