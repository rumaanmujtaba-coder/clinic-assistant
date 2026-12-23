import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PUBLIC_ROUTES, mockApi } from "./apiMock";
import { renderApp } from "./helpers";
import { CallSession, Player, pcm16ToFloat, voiceUrl, type CallStatus } from "../src/patient/call/callClient";

// Browser phone (ADR 0026). No audio device in jsdom: the session's message handling and the
// page's fixed content are tested here; the live path is tested through the gateway.
afterEach(() => vi.unstubAllGlobals());

describe("call page", () => {
  it("shows the AI disclosure, a disabled keypad before the call and the non-AI paths", async () => {
    mockApi({ ...PUBLIC_ROUTES });
    renderApp("/call");
    expect(await screen.findByRole("heading", { level: 1, name: "Call the clinic" })).toBeTruthy();
    expect(screen.getByTestId("ai-disclosure")).toBeTruthy();
    expect((screen.getByRole("button", { name: "0, talk to a member of staff" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId("call-status").textContent).toContain("Not connected");
    expect(screen.getAllByRole("link", { name: "Find a time" }).some((a) => a.getAttribute("href") === "/book")).toBe(true);
    await waitFor(() => expect(screen.getAllByText("+92 51 0000000").length).toBeGreaterThan(0));
  });

  it("without a microphone the call falls back to the front desk", async () => {
    mockApi({ ...PUBLIC_ROUTES });
    vi.stubGlobal("navigator", { ...navigator, mediaDevices: { getUserMedia: vi.fn(async () => { throw new Error("denied"); }) } });
    renderApp("/call");
    await userEvent.click(await screen.findByTestId("call-start"));
    expect((await screen.findByTestId("call-fallback")).textContent).toContain("Microphone not available");
  });
});

describe("call client", () => {
  it("decodes PCM16 little-endian", () => {
    const buf = new ArrayBuffer(4);
    const v = new DataView(buf);
    v.setInt16(0, 16384, true);
    v.setInt16(2, -32768, true);
    expect(Array.from(pcm16ToFloat(buf))).toEqual([0.5, -1]);
  });

  it("uses the same-origin voice endpoint", () => {
    expect(voiceUrl({ protocol: "http:", host: "127.0.0.1:28000" } as Location)).toBe("ws://127.0.0.1:28000/voice/call");
    expect(voiceUrl({ protocol: "https:", host: "clinic.local" } as Location)).toBe("wss://clinic.local/voice/call");
  });

  it("plays audio, flushes on stop and reports the flush time; follows state and emergency", () => {
    const statuses: CallStatus[] = [];
    const ev = { onStatus: (s: CallStatus) => statuses.push(s), onSpeaking: vi.fn(), onEmergency: vi.fn(), onAiUnavailable: vi.fn() };
    const s = new CallSession(ev);
    const play = vi.fn();
    const flush = vi.fn(() => 1.5);
    const send = vi.fn();
    Object.assign(s, { player: { play, flush }, ws: { send, readyState: 1 } });
    s.onMessage(new ArrayBuffer(8));
    expect(play).toHaveBeenCalledOnce();
    expect(ev.onSpeaking).toHaveBeenLastCalledWith(true);
    s.onMessage(JSON.stringify({ type: "stop" }));
    expect(flush).toHaveBeenCalledOnce();
    expect(send).toHaveBeenCalledWith(JSON.stringify({ type: "stopped", ms: 1.5 }));
    s.onMessage(JSON.stringify({ type: "state", state: "transferred" }));
    s.onMessage(JSON.stringify({ type: "emergency" }));
    s.onMessage(JSON.stringify({ type: "ai_unavailable" }));
    expect(statuses).toEqual(["transferred"]);
    expect(ev.onEmergency).toHaveBeenCalledOnce();
    expect(ev.onAiUnavailable).toHaveBeenCalledOnce();
  });

  it("keys go to the server as JSON", () => {
    const s = new CallSession({ onStatus: vi.fn(), onSpeaking: vi.fn(), onEmergency: vi.fn(), onAiUnavailable: vi.fn() });
    const send = vi.fn();
    Object.assign(s, { ws: { send, readyState: WebSocket.OPEN } });
    s.key("0");
    expect(send).toHaveBeenCalledWith(JSON.stringify({ type: "key", digit: "0" }));
  });

  it("the player stops every scheduled buffer on flush", () => {
    const stop = vi.fn();
    const ctx = {
      currentTime: 0,
      destination: {},
      createBuffer: (_c: number, n: number) => ({ duration: n / 24000, getChannelData: () => new Float32Array(n) }),
      createBufferSource: () => ({ connect: vi.fn(), start: vi.fn(), stop, buffer: null, onended: null }),
    } as unknown as AudioContext;
    const p = new Player(ctx);
    p.play(new ArrayBuffer(480));
    p.play(new ArrayBuffer(480));
    expect(p.busy).toBe(true);
    p.flush();
    expect(stop).toHaveBeenCalledTimes(2);
    expect(p.busy).toBe(false);
  });
});

// ADR 0036: push-to-talk, "Type instead", keyboard digits (R-1).
describe("call input (push-to-talk, typed, keyboard digits)", () => {
  const evs = () => ({ onStatus: vi.fn(), onSpeaking: vi.fn(), onEmergency: vi.fn(), onAiUnavailable: vi.fn() });

  it("maps keyboard keys to keypad digits (Latin, Urdu and Arabic-Indic)", async () => {
    const { keypadDigit } = await import("../src/patient/call/callClient");
    expect(["1", "0", "۳", "٧", "a", " ", "F1"].map(keypadDigit)).toEqual(["1", "0", "3", "7", null, null, null]);
  });

  it("push-to-talk: frames only while held; hold and release go to the server; hands-free by default", () => {
    const s = new CallSession(evs());
    const send = vi.fn();
    Object.assign(s, { ws: { send, readyState: WebSocket.OPEN } });
    expect(s.sendsAudio()).toBe(true); // hands-free default
    s.setPushToTalk(true);
    expect(s.sendsAudio()).toBe(false);
    s.pttDown();
    s.pttDown(); // key repeat: one press
    expect(s.sendsAudio()).toBe(true);
    s.pttUp();
    s.pttUp();
    expect(s.sendsAudio()).toBe(false);
    s.setPushToTalk(false);
    expect(send.mock.calls.map((c) => c[0])).toEqual([
      JSON.stringify({ type: "ptt", mode: true }),
      JSON.stringify({ type: "ptt", down: true }),
      JSON.stringify({ type: "ptt", down: false }),
      JSON.stringify({ type: "ptt", mode: false }),
    ]);
  });

  it("typed text is sent trimmed and capped; empty text is not sent", () => {
    const s = new CallSession(evs());
    const send = vi.fn();
    Object.assign(s, { ws: { send, readyState: WebSocket.OPEN } });
    expect(s.text("   ")).toBe(false);
    expect(s.text("  ji haan ")).toBe(true);
    s.text("x".repeat(400));
    expect(send.mock.calls[0][0]).toBe(JSON.stringify({ type: "text", value: "ji haan" }));
    expect(JSON.parse(send.mock.calls[1][0]).value.length).toBe(300);
  });

  async function inCallPage() {
    mockApi({ ...PUBLIC_ROUTES });
    const calls = {
      key: vi.spyOn(CallSession.prototype, "key").mockImplementation(() => undefined),
      text: vi.spyOn(CallSession.prototype, "text").mockImplementation(() => true),
      ptt: vi.spyOn(CallSession.prototype, "setPushToTalk").mockImplementation(() => undefined),
      down: vi.spyOn(CallSession.prototype, "pttDown").mockImplementation(() => undefined),
      up: vi.spyOn(CallSession.prototype, "pttUp").mockImplementation(() => undefined),
    };
    vi.spyOn(CallSession.prototype, "start").mockImplementation(async function (this: CallSession) {
      (this as unknown as { ev: { onStatus(s: CallStatus): void } }).ev.onStatus("active");
    });
    vi.spyOn(CallSession.prototype, "hangup").mockImplementation(() => undefined);
    renderApp("/call");
    await userEvent.click(await screen.findByTestId("call-start"));
    await waitFor(() => expect(screen.getByTestId("call-status").textContent).toContain("Connected"));
    return calls;
  }

  it("keyboard digits 0-9 press keypad keys; not while typing in a box", async () => {
    const c = await inCallPage();
    await userEvent.keyboard("1");
    await userEvent.keyboard("0");
    await userEvent.keyboard("۲");
    expect(c.key.mock.calls.map((x) => x[0])).toEqual(["1", "0", "2"]);
    await userEvent.type(screen.getByTestId("call-type"), "12");
    expect(c.key).toHaveBeenCalledTimes(3);
    vi.restoreAllMocks();
  });

  it("push-to-talk is off by default; Space and the button hold and release", async () => {
    const c = await inCallPage();
    const user = userEvent.setup();
    expect(screen.queryByTestId("call-ptt-hold")).toBeNull();
    await user.keyboard(" ");
    expect(c.down).not.toHaveBeenCalled(); // hands-free: Space does nothing
    await user.click(screen.getByTestId("call-ptt-toggle"));
    expect(c.ptt).toHaveBeenLastCalledWith(true);
    await user.keyboard("[Space>]");
    expect(c.down).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId("call-ptt-hold").getAttribute("aria-pressed")).toBe("true");
    await user.keyboard("[/Space]");
    expect(c.up).toHaveBeenCalled();
    const hold = screen.getByTestId("call-ptt-hold");
    await user.pointer({ keys: "[MouseLeft>]", target: hold });
    expect(c.down).toHaveBeenCalledTimes(2);
    await user.pointer({ keys: "[/MouseLeft]", target: hold });
    expect(c.up.mock.calls.length).toBeGreaterThanOrEqual(2);
    vi.restoreAllMocks();
  });

  it("Type instead sends the text, shows it, and says it is a browser-call feature", async () => {
    const c = await inCallPage();
    expect(screen.getByText("Browser call only: on a real phone line only the keypad works.")).toBeTruthy();
    await userEvent.type(screen.getByTestId("call-type"), "change{Enter}");
    expect(c.text).toHaveBeenCalledWith("change");
    expect(screen.getByTestId("call-typed-list").textContent).toContain("change");
    expect((screen.getByTestId("call-type") as HTMLInputElement).value).toBe("");
    vi.restoreAllMocks();
  });
});

it("after Start call, focus is not on Hang up: Space never ends the call", async () => {
  mockApi({ ...PUBLIC_ROUTES });
  vi.spyOn(CallSession.prototype, "start").mockImplementation(async function (this: CallSession) {
    (this as unknown as { ev: { onStatus(s: CallStatus): void } }).ev.onStatus("active");
  });
  const hangup = vi.spyOn(CallSession.prototype, "hangup").mockImplementation(() => undefined);
  renderApp("/call");
  await userEvent.click(await screen.findByTestId("call-start"));
  await waitFor(() => expect(screen.getByTestId("call-hangup")).toBeTruthy());
  expect(document.activeElement).not.toBe(screen.getByTestId("call-hangup"));
  await userEvent.keyboard(" ");
  expect(hangup).not.toHaveBeenCalled();
  vi.restoreAllMocks();
});
