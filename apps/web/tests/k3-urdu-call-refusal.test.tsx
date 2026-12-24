import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { json, mockApi } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

// K-3 (ADR 0039 §9): an Urdu staff reply the call voice cannot speak is refused by the server
// with a reason code; the console shows a clear, localised reason. Synthetic data only.
afterEach(() => vi.unstubAllGlobals());
beforeEach(() => window.sessionStorage.clear());

const WELCOME = { id: 1, role: "assistant", text: "Hello, I am the clinic's automated assistant.", template_key: "chat.welcome", created_at: "2031-01-01T09:00:00Z" };

function setup(detail: unknown) {
  const view = () => ({ id: "c1", mode: "human", language: "ur", channel: "voice", patient: null, escalations: [], messages: [WELCOME] });
  signInAs("front_desk");
  mockApi({
    "GET /api/frontdesk/conversations": () => [{ id: "c1", created_at: "2031-01-01T09:00:00Z", mode: "human", channel: "voice", patient_id: null, patient_name: null, mrn: null, last_activity: "2031-01-01T09:00:00Z", urgency: "routine", escalated: false, needs_staff: true }],
    "GET /api/frontdesk/conversations/c1": () => view(),
    "POST /api/frontdesk/conversations/c1/messages": () => json({ detail }, 422),
  });
}

describe("Urdu staff text on a call", () => {
  it("mixed script: the reason is shown and nothing is sent", async () => {
    setup({ code: "voice_urdu_not_convertible", reason_code: "voice.urdu_mixed_script", reason: "x" });
    renderApp("/staff/frontdesk/conversations");
    await userEvent.click(within(await screen.findByTestId("conv-list")).getByRole("button"));
    await userEvent.type(await screen.findByLabelText(/Your message/), "Dr صاحب");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect((await screen.findByTestId("staff-blocked")).textContent).toContain("whole message in Urdu script, or the whole message in English");
  });

  it("feature off: the English-only reason is shown", async () => {
    setup("voice_english_only");
    renderApp("/staff/frontdesk/conversations");
    await userEvent.click(within(await screen.findByTestId("conv-list")).getByRole("button"));
    await userEvent.type(await screen.findByLabelText(/Your message/), "شکریہ");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect((await screen.findByTestId("staff-blocked")).textContent).toContain("Urdu script cannot be spoken on a call yet");
  });
});
