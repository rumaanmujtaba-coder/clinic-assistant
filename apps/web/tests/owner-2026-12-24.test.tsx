import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PUBLIC_ROUTES, SLOT, mockApi } from "./apiMock";
import { renderApp } from "./helpers";
import { CallSession, keypadDigit } from "../src/patient/call/callClient";
import { PATIENT_TOKEN_KEY } from "../src/patient/PatientSession";

// Owner chat / call test 2026-12-24 (ADR 0038): C-a (typed identity -> the code stage), U-1
// (which appointment, change by chat), U-2 (* / "Repeat options"), U-4 (a key stops playback).
// Synthetic data only; the server decides every reply (the client sends numbers / keys).
afterEach(() => vi.unstubAllGlobals());
beforeEach(() => window.sessionStorage.clear());

const msg = (id: number, role: string, text: string, template_key: string | null = null) => ({
  id,
  role,
  text,
  template_key,
  created_at: "2031-01-01T09:00:00Z",
  author: null,
});
const WELCOME = msg(1, "assistant", "Hello, I am the clinic's automated assistant.", "chat.welcome");
const view = (messages: unknown[], verified = false) => ({ id: "c1", mode: "ai", verified, language: "en", messages });
const APPTS = [
  { appointment_id: "a-1", provider_name: "Dr Synthetic One", starts_at: "2031-01-02T05:00:00Z" },
  { appointment_id: "a-2", provider_name: "Dr Synthetic Two", starts_at: "2031-01-03T06:00:00Z" },
  { appointment_id: "a-3", provider_name: "Dr Synthetic Three", starts_at: "2031-01-04T07:00:00Z" },
];

describe("C-a: identity typed in the chat", () => {
  it("opens the verification form at the code stage with the started verification", async () => {
    const sent = msg(3, "assistant", "If the details match, a code was sent.", "chat.verify_code_sent");
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/chat/status": { assistant: "available" },
      "POST /api/chat/conversations": { token: "chat-tok", ...view([WELCOME]) },
      "POST /api/chat/conversations/current/messages": () => ({
        ...view([WELCOME, msg(2, "patient", "my MRN is [MRN]"), sent]),
        new_messages: [sent],
        action: "verify_identity",
        ui: { kind: "verify", verification_id: "ver-123456789012" },
      }),
      "POST /api/patient/verify/confirm": { status: "failed" },
    });
    renderApp("/book/chat");
    await screen.findByText(/automated assistant/);
    await userEvent.type(screen.getByLabelText("Your message"), "my MRN is SYN-000101");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    const form = await screen.findByTestId("chat-verify");
    const code = within(form).getByLabelText(/code/i);
    await userEvent.type(code, "123456");
    await userEvent.click(within(form).getByRole("button", { name: /confirm|verify/i }));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/patient/verify/confirm")).toBe(true));
    const body = calls.find((c) => c.path === "/api/patient/verify/confirm")!.body as { verification_id: string };
    expect(body.verification_id).toBe("ver-123456789012");
  });
});

describe("U-1: which appointment (chat)", () => {
  it("lists the appointments as numbered buttons with More, and a button sends its number", async () => {
    window.sessionStorage.setItem(PATIENT_TOKEN_KEY, "pt-1");
    const ask = msg(3, "assistant", "Which appointment? Choose one below.", "chat.appointment_choose");
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/chat/status": { assistant: "available" },
      "POST /api/chat/conversations": { token: "chat-tok", ...view([WELCOME]) },
      "POST /api/chat/conversations/current/messages": (req) => {
        const text = (req.body as { text: string }).text;
        if (text === "2") {
          const rb = msg(5, "assistant", "Cancel the appointment shown below?", "chat.cancel_confirm");
          return { ...view([WELCOME, rb], true), new_messages: [rb], action: "cancel_confirm", ui: { kind: "options", options: ["1", "2"], appointment: APPTS[1] } };
        }
        return { ...view([WELCOME, ask], true), new_messages: [ask], action: "appointments", ui: { kind: "appointments", appointments: APPTS, more: true } };
      },
    });
    renderApp("/book/chat");
    await screen.findByText(/automated assistant/);
    await userEvent.type(screen.getByLabelText("Your message"), "cancel my appointment");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    const list = await screen.findByTestId("chat-appointments");
    const buttons = within(list).getAllByRole("button");
    expect(buttons.map((b) => b.textContent)).toEqual([
      expect.stringContaining("Dr Synthetic One"),
      expect.stringContaining("Dr Synthetic Two"),
      expect.stringContaining("Dr Synthetic Three"),
      "More appointments",
    ]);
    await userEvent.click(buttons[1]);
    const chosen = await screen.findByTestId("chat-chosen-appointment");
    expect(chosen.textContent).toContain("Dr Synthetic Two");
    const sentTexts = calls.filter((c) => c.path === "/api/chat/conversations/current/messages").map((c) => (c.body as { text: string }).text);
    expect(sentTexts).toEqual(["cancel my appointment", "2"]);
  });

  it("a time chosen while changing an appointment is booked with reschedule_of", async () => {
    window.sessionStorage.setItem(PATIENT_TOKEN_KEY, "pt-2");
    const offered = msg(3, "assistant", "Here are some times.", "chat.slots_offered");
    const slot = { slot_id: SLOT.id, provider_name: SLOT.provider_name, starts_at: SLOT.starts_at, reschedule_of: "a-2" };
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/chat/status": { assistant: "available" },
      "POST /api/chat/conversations": { token: "chat-tok", ...view([WELCOME]) },
      "POST /api/chat/conversations/current/messages": () => ({
        ...view([WELCOME, offered], true),
        new_messages: [offered],
        action: "change_slots",
        ui: { kind: "slots", slots: [slot], reschedule_of: "a-2" },
      }),
      "POST /api/chat/conversations/current/book": () => ({ ...view([WELCOME], true), appointment_id: "a-9", new_messages: [], ui: null }),
    });
    renderApp("/book/chat");
    await screen.findByText(/automated assistant/);
    await userEvent.type(screen.getByLabelText("Your message"), "1");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await userEvent.click(within(await screen.findByTestId("chat-slots")).getAllByRole("button")[0]);
    await waitFor(() => expect(calls.some((c) => c.path === "/api/chat/conversations/current/book")).toBe(true));
    const book = calls.find((c) => c.path === "/api/chat/conversations/current/book")!;
    expect(book.body).toEqual({ slot_id: SLOT.id, reschedule_of: "a-2" });
  });
});

describe("U-2 / U-4: call keys", () => {
  const evs = () => ({ onStatus: vi.fn(), onSpeaking: vi.fn(), onEmergency: vi.fn(), onAiUnavailable: vi.fn() });

  it("* is a keypad key (hear the options again)", () => {
    expect(keypadDigit("*")).toBe("*");
    expect(keypadDigit("#")).toBe(null);
  });

  it("interrupt goes to the server as JSON; the player is left to the server", () => {
    const s = new CallSession(evs());
    const send = vi.fn();
    const flush = vi.fn();
    Object.assign(s, { ws: { send, readyState: WebSocket.OPEN }, player: { flush, play: vi.fn() } });
    s.interrupt("space");
    expect(send).toHaveBeenCalledWith(JSON.stringify({ type: "interrupt", source: "space" }));
    expect(flush).not.toHaveBeenCalled(); // a protected message is never cut by the client
  });

  it("the call page has a star key and a Repeat options button (disabled before the call)", async () => {
    mockApi({ ...PUBLIC_ROUTES });
    renderApp("/call");
    expect(await screen.findByRole("button", { name: "Star, hear the options again" })).toBeTruthy();
    expect((screen.getByTestId("call-repeat") as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId("call-repeat").textContent).toBe("Repeat options");
  });
});
