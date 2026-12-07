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
