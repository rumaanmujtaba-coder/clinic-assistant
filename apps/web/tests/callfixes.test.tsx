import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mockApi } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

// ADR 0030 (owner manual testing 2026-12-22): callback queue (item 6), "waiting for staff" and the
// call link in the Live queue (item 5), "[unclear audio]" in the staff transcript (item 4).
const CB = [
  { id: "a1", created_at: "2031-01-01T09:30:00Z", urgency: "emergency", reason: "staff_unavailable", language: "en", phone: null, conversation_id: "c1", status: "open", status_at: null },
  { id: "a2", created_at: "2031-01-01T08:00:00Z", urgency: "review", reason: "book", language: "ur", phone: "+923001234567", conversation_id: "c2", status: "no_answer", status_at: "2031-01-01T08:10:00Z" },
];

describe("callback queue", () => {
  it("lists in the server's order with phone, reason, language, transcript link; records an outcome", async () => {
    signInAs("front_desk");
    const { calls } = mockApi({
      "GET /api/frontdesk/callbacks": CB,
      "POST /api/frontdesk/callbacks/a2/outcome": { id: "a2", status: "done" },
    });
    renderApp("/staff/frontdesk/callbacks");
    // One list per urgency, the most urgent first.
    const tables = await screen.findAllByRole("table");
    expect(tables.map((x) => x.getAttribute("aria-label"))).toEqual(["Callback queue: Emergency", "Callback queue: Review"]);
    const rows = tables.flatMap((x) => within(x).getAllByRole("row").slice(1));
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain("Emergency");
    expect(rows[0].textContent).toContain("Nobody took the call");
    expect(rows[0].textContent).toContain("Not known (browser call)");
    expect(rows[1].textContent).toContain("+923001234567");
    expect(rows[1].textContent).toContain("Book an appointment");
    expect(rows[1].textContent).toContain("Urdu");
    expect(rows[1].textContent).toContain("No answer");
    expect(within(rows[1]).getByRole("link", { name: "Open the transcript" }).getAttribute("href")).toBe("/staff/frontdesk/conversations?c=c2");
    expect(within(rows[1]).getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? b.textContent)).toEqual(["Called back", "More actions: +923001234567"]);
    await userEvent.click(within(rows[1]).getByRole("button", { name: /^More actions/ }));
    await userEvent.click(within(rows[1]).getByRole("button", { name: "Done" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ outcome: "done" });
  });

  it("shows an empty state", async () => {
    signInAs("front_desk");
    mockApi({ "GET /api/frontdesk/callbacks": [] });
    renderApp("/staff/frontdesk/callbacks");
    expect(await screen.findByText("Nobody is waiting for a call back.")).toBeTruthy();
  });
});

describe("live queue: waiting for staff", () => {
  it("marks a call waiting for staff and links to it", async () => {
    signInAs("front_desk");
    mockApi({
      "GET /api/frontdesk/queue": [
        { id: "q1", kind: "voice_staff_requested", urgency: "review", reason_codes: ["voice.staff_requested"], patient_id: null, patient_name: null, created_at: "2031-01-01T09:00:00Z", conversation_id: "c9", channel: "voice", waiting_staff: true },
      ],
    });
    renderApp("/staff/frontdesk/queue");
    expect(await screen.findByTestId("queue-waiting")).toBeTruthy();
    expect(screen.getByText(/Call: asked for staff/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open the call" }).getAttribute("href")).toBe("/staff/frontdesk/conversations?c=c9");
  });
});

describe("live chats: unclear audio", () => {
  it("opens the call from ?c= and greys unclear audio as a label, never its text", async () => {
    signInAs("front_desk");
    mockApi({
      "GET /api/frontdesk/conversations": [
        { id: "c9", created_at: "2031-01-01T09:00:00Z", mode: "ai", channel: "voice", patient_id: null, patient_name: null, mrn: null, last_activity: "2031-01-01T09:00:00Z", urgency: "routine", escalated: false, needs_staff: true, waiting_staff: true },
      ],
      "GET /api/frontdesk/conversations/c9": {
        id: "c9", mode: "ai", channel: "voice", language: "en", patient: null, escalations: [],
        messages: [
          { id: 1, role: "patient", text: "It's a very good thing.", template_key: null, created_at: "2031-01-01T09:00:01Z", author: null, unclear: true },
          { id: 2, role: "patient", text: "I need a person", template_key: null, created_at: "2031-01-01T09:00:02Z", author: null },
        ],
      },
    });
    renderApp("/staff/frontdesk/conversations?c=c9");
    const unclear = await screen.findByTestId("unclear-audio");
    expect(unclear.textContent).toContain("[unclear audio]");
    expect(unclear.textContent).not.toContain("very good thing");
    expect(screen.getByText("I need a person")).toBeTruthy();
    expect(screen.getByText(/Waiting for staff/)).toBeTruthy();
  });
});
