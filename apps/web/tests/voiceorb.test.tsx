import { readFileSync } from "node:fs";
import { join } from "node:path";
import { act, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CallSession, type CallEvents, type CallStatus } from "../src/patient/call/callClient";
import { orbState } from "../src/patient/call/VoiceOrb";
import { PUBLIC_ROUTES, mockApi } from "./apiMock";
import { renderApp } from "./helpers";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("voice orb", () => {
  it("maps every call status to one state", () => {
    const quiet = (s: CallStatus) => orbState(s, false);
    expect((["idle", "connecting", "consent", "active", "keypad", "staff"] as const).map(quiet)).toEqual(["idle", "connecting", "listening", "listening", "listening", "listening"]);
    expect((["transferred", "declined"] as const).map(quiet)).toEqual(["waiting", "waiting"]);
    expect((["ended", "unavailable", "busy", "mic_denied"] as const).map(quiet)).toEqual(["off", "off", "off", "off"]);
    expect(orbState("active", true)).toBe("speaking");
    expect(orbState("ended", true)).toBe("off"); // late audio never revives an ended call
  });

  it("every animation is declared only when motion is allowed", () => {
    const css = readFileSync(join(__dirname, "..", "src", "patient", "call", "voiceorb.css"), "utf8");
    const at = css.indexOf("@media (prefers-reduced-motion: no-preference)");
    const end = css.indexOf("\n}", at);
    const outside = css.slice(0, at) + css.slice(end);
    expect(css.slice(at, end)).toMatch(/animation:/);
    expect(outside).not.toMatch(/animation(-\w+)?:/);
  });
});

it("/call: the words always say the state; an emergency is a red alert and stills the orb", async () => {
  let ev!: CallEvents;
  vi.spyOn(CallSession.prototype, "start").mockImplementation(async function (this: CallSession) {
    ev = (this as unknown as { ev: CallEvents }).ev;
    ev.onStatus("connecting");
  });
  vi.spyOn(CallSession.prototype, "hangup").mockImplementation(() => undefined);
  mockApi({ ...PUBLIC_ROUTES });
  renderApp("/call");
  await userEvent.click(await screen.findByTestId("call-start"));
  const status = screen.getByTestId("call-status");
  expect(status.textContent).toContain("Connecting");
  expect(status.textContent).not.toContain("listening"); // nothing is heard yet
  act(() => ev.onStatus("active"));
  expect(status.textContent).toMatch(/listening.*Connected/);
  act(() => ev.onSpeaking(true));
  expect(status.textContent).toMatch(/speaking.*Connected/);
  act(() => { ev.onSpeaking(false); ev.onStatus("transferred"); });
  expect(status.textContent).toContain("Waiting for a member of staff");
  act(() => ev.onEmergency());
  const alert = screen.getByRole("alert");
  expect(alert.textContent).toContain("⚠");
  expect(alert.textContent).toContain("Please listen to the instructions");
  expect(alert.querySelector("button")).toBeNull();
  expect(screen.getByTestId("voice-orb").hasAttribute("data-quiet")).toBe(true);
  expect(screen.getByTestId("ai-disclosure")).toBeTruthy();
});
