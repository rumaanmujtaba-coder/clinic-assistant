import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PUBLIC_ROUTES, json, mockApi } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

// Owner items E-x (triage proposal never below the floor), D-a (persistent "staff handling"
// status for the patient) and D-b (chat hand-back refused while an emergency is open).
// Synthetic data only.
afterEach(() => vi.unstubAllGlobals());
beforeEach(() => window.sessionStorage.clear());

const WELCOME = { id: 1, role: "assistant", text: "Hello, I am the clinic's automated assistant.", template_key: "chat.welcome", created_at: "2031-01-01T09:00:00Z", author: null };
const JOINED = { id: 2, role: "assistant", text: "A member of staff has joined.", template_key: "chat.staff_joined", created_at: "2031-01-01T09:01:00Z", author: null };

describe("E-x: triage proposal raised to the escalation floor", () => {
  it("serves the raised level, offers nothing below the floor, and confirm sends the raised level", async () => {
    signInAs("nurse");
    const { calls } = mockApi({
      "GET /api/triage/drafts": [
        {
          id: "t1",
          proposed: "emergency",
          stored_proposed: "urgent",
          raised_to_floor: true,
          allowed_levels: ["emergency"],
          rationale: ["severity.severe.onset_today", "raised_to_floor.emergency"],
          created_at: "2031-01-01T09:00:00Z",
          patient: null,
          conversation_id: "c1",
          open_escalations: ["emergency"],
          floor: "emergency",
          answers: { onset: "today", severity: "severe", history: "none" },
          complaint: "Synthetic headache",
        },
      ],
      "POST /api/triage/t1/confirm": { id: "t2", urgency: "emergency", changed: true, raised_to_floor: true },
    });
    renderApp("/staff/clinician/triage");
    await userEvent.click(await screen.findByTestId("triage-open"));
    const card = await screen.findByTestId("triage-draft");
    const select = within(card).getByLabelText("Level") as HTMLSelectElement;
    expect([...select.options].map((o) => o.value)).toEqual(["emergency"]);
    expect(select.value).toBe("emergency");
    expect(within(card).getByTestId("triage-raised").textContent).toContain("Urgent");
    // the confirm button confirms the raised level, with no reason field (the server adds one)
    expect(within(card).queryByLabelText("Reason for the change")).toBeNull();
    await userEvent.click(within(card).getByRole("button", { name: "Confirm proposed level" }));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ urgency: "emergency" });
    expect(await screen.findByText("Saved and recorded in the audit log.")).toBeTruthy();
  });
});

describe("D-a: patient sees a persistent staff status", () => {
  it("shows the status while staff hold the chat and removes it after the hand-back", async () => {
    let mode = "human";
    const view = () => ({ id: "c1", mode, verified: false, language: "en", messages: [WELCOME, JOINED] });
    mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/chat/status": { assistant: "available" },
      "POST /api/chat/conversations": () => ({ token: "chat-tok-da", ...view() }),
      "GET /api/chat/conversations/current": () => view(),
      "POST /api/chat/conversations/current/messages": () => ({ ...view(), new_messages: [], action: "human", ui: null }),
    });
    renderApp("/book/chat");
    const status = await screen.findByTestId("chat-human");
    expect(status.getAttribute("role")).toBe("status");
    expect(status.textContent).toBe("A member of staff is handling this conversation.");
    // still there after a patient message (persistent, not a one-off message)
    await userEvent.type(screen.getByLabelText("Your message"), "hello");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(screen.getByTestId("chat-human")).toBeTruthy());
    // hand-back: the next turn reports mode ai and the status goes away
    mode = "ai";
    await userEvent.type(screen.getByLabelText("Your message"), "thanks");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await waitFor(() => expect(screen.queryByTestId("chat-human")).toBeNull());
  });
});

describe("D-b: chat hand-back refused while an emergency is open", () => {
  const EMERGENCY = { id: "e1", severity: "emergency", reason_codes: ["rf.stroke"], source: "rules", raised_at: "2031-01-01T09:02:00Z", open: true, actions: ["call_patient"] };
  const summary = { id: "c1", created_at: "2031-01-01T09:00:00Z", mode: "human", patient_id: null, patient_name: null, mrn: null, last_activity: "2031-01-01T09:00:00Z", urgency: "emergency", escalated: true, needs_staff: false };

  it("disables hand-back with the reason when the emergency is known", async () => {
    signInAs("front_desk");
    mockApi({
      "GET /api/frontdesk/conversations": () => [summary],
      "GET /api/frontdesk/conversations/c1": () => ({ id: "c1", mode: "human", channel: "chat", language: "en", patient: null, escalations: [EMERGENCY], messages: [WELCOME] }),
    });
    renderApp("/staff/frontdesk/conversations?c=c1");
    const btn = await screen.findByTestId("conv-handback");
    expect((btn as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId("handback-blocked").textContent).toContain("emergency is open on this chat");
  });

  it("shows the server's refusal reason instead of a generic error", async () => {
    signInAs("front_desk");
    mockApi({
      "GET /api/frontdesk/conversations": () => [summary],
      // a stale view without the emergency: the server is the authority and refuses
      "GET /api/frontdesk/conversations/c1": () => ({ id: "c1", mode: "human", channel: "chat", language: "en", patient: null, escalations: [], messages: [WELCOME] }),
      "POST /api/frontdesk/conversations/c1/handback": () => json({ detail: "emergency_open" }, 409),
    });
    renderApp("/staff/frontdesk/conversations?c=c1");
    await userEvent.click(await screen.findByTestId("conv-handback"));
    expect(await screen.findByText(/Hand-back refused: an emergency is open on this conversation/)).toBeTruthy();
  });
});
