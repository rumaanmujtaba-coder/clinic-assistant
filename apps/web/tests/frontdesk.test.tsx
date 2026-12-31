import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { APPT, PUBLIC_ROUTES, json, mockApi } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

const PATIENT = { id: "pat-1", mrn: "SYN-000201", name: "Synthetic Patient Two", date_of_birth: "1975-06-15" };

describe("front-desk queue", () => {
  it("renders cards in the server's order (escalations pinned): the reason as the title, ONE severity pill as icon + text", async () => {
    const items = [
      { id: "q1", kind: "escalation", urgency: "emergency", reason_codes: ["rf.chest_pain"], patient_id: "p1", patient_name: "Synthetic A", created_at: "2031-01-01T09:05:00Z" },
      { id: "q2", kind: "identity_locked", urgency: "urgent", reason_codes: ["verify.locked"], patient_id: null, patient_name: null, created_at: "2031-01-01T08:00:00Z" },
      { id: "q3", kind: "staff_message_blocked", urgency: "review", reason_codes: ["guard.unavailable_non_template_text"], patient_id: "p2", patient_name: "Synthetic B", created_at: "2031-01-01T07:00:00Z" },
      { id: "q4", kind: "future_kind", urgency: "info", reason_codes: [], patient_id: null, patient_name: null, created_at: "2031-01-01T06:00:00Z" },
    ];
    signInAs("front_desk");
    mockApi({ "GET /api/frontdesk/queue": items });
    renderApp("/staff/frontdesk/queue");
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    const cell = (r: HTMLElement, i: number) => within(r).getAllByRole("cell")[i];
    expect(rows.map((r) => cell(r, 1).textContent)).toEqual(["‼Emergency", "⚠Urgent", "◔Review", "ℹInfo"]);
    expect(cell(rows[0], 0).textContent).toContain("Other: chest pain");
    expect(rows.slice(1).map((r) => cell(r, 0).textContent)).toEqual(["Identity check locked", "Staff message not sent", "future_kind"]);
    // One pill per card (UI refresh 4): "Red flag" is not said a second time.
    for (const r of rows) expect(r.querySelectorAll(".badge")).toHaveLength(1);
    expect(rows[0].textContent).not.toContain("Red flag");
    expect(rows[0].textContent).toContain("rf.chest_pain");
    // The reserved look is for the red flag only; an urgent item that is not an escalation is amber.
    expect(rows.map((r) => r.getAttribute("data-tone"))).toEqual(["flag", "warning", "review", "none"]);
    expect(table.querySelectorAll('[data-kind="redFlag"]')).toHaveLength(1);
    // Not re-sortable: the pinned order cannot be lost by a header click.
    expect(within(table).queryAllByRole("button")).toHaveLength(0);
    expect(screen.getByText(/Live chats are on the Live chats page/)).toBeTruthy();
  });

  it("shows an empty state", async () => {
    signInAs("front_desk");
    mockApi({ "GET /api/frontdesk/queue": [] });
    renderApp("/staff/frontdesk/queue");
    expect(await screen.findByText("The queue is empty. Nothing needs attention right now.")).toBeTruthy();
  });
});

describe("staff messages", () => {
  it("a blocked message says 'Not sent — phone the patient' with the reason code", async () => {
    signInAs("front_desk");
    const { calls } = mockApi({
      "GET /api/frontdesk/patients": [PATIENT],
      "GET /api/frontdesk/messages": [
        { id: "m0", patient_id: PATIENT.id, author: "Front Desk", body: "Earlier note", status: "blocked", reason_code: "guard.unavailable_non_template_text", human_authored: true, created_at: "2031-01-01T08:00:00Z" },
      ],
      "POST /api/frontdesk/messages": { id: "m1", status: "blocked", reason_code: "guard.unavailable_non_template_text", human_authored: true },
    });
    renderApp("/staff/frontdesk/messages");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Find a patient", { exact: false }), "SYN");
    await user.click(screen.getByRole("button", { name: "Search" }));
    await user.click(await screen.findByTestId("patient-hit"));
    expect(await screen.findByTestId("human-badge")).toBeTruthy();
    expect(screen.getByTestId("human-badge").textContent).toContain("Staff-written (human)");
    await user.type(screen.getByLabelText("Message"), "Please call us about your appointment.");
    await user.click(screen.getByRole("button", { name: "Send message" }));
    const blocked = await screen.findByTestId("message-blocked");
    expect(blocked.textContent).toContain("Not sent — phone the patient");
    expect(blocked.textContent).toContain("guard.unavailable_non_template_text");
    const post = calls.find((c) => c.method === "POST" && c.path === "/api/frontdesk/messages")!;
    expect(post.body).toEqual({ patient_id: PATIENT.id, body: "Please call us about your appointment." });
    expect(post.headers.get("Authorization")).toBe("Bearer tok-front_desk");
  });
});

describe("staff messages after the checks (ADR 0022)", () => {
  async function write(text: string) {
    renderApp("/staff/frontdesk/messages");
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Find a patient", { exact: false }), "SYN");
    await user.click(screen.getByRole("button", { name: "Search" }));
    await user.click(await screen.findByTestId("patient-hit"));
    await user.type(await screen.findByLabelText("Message"), text);
    await user.click(screen.getByRole("button", { name: "Send message" }));
  }

  it("clinical content: not sent, staff told clinical advice must come from a clinician", async () => {
    signInAs("front_desk");
    mockApi({
      "GET /api/frontdesk/patients": [PATIENT],
      "GET /api/frontdesk/messages": [],
      "POST /api/frontdesk/messages": { id: "m2", status: "blocked", reason_code: "content.dose", block_kind: "clinical", human_authored: true },
    });
    await write("Take 2 tablets.");
    const blocked = await screen.findByTestId("message-blocked");
    expect(blocked.textContent).toContain("Clinical advice must come from a clinician — please phone the patient.");
    expect(blocked.textContent).toContain("content.dose");
  });

  it("passed both checks: sent", async () => {
    signInAs("front_desk");
    mockApi({
      "GET /api/frontdesk/patients": [PATIENT],
      "GET /api/frontdesk/messages": [],
      "POST /api/frontdesk/messages": { id: "m3", status: "sent", reason_code: "pass", block_kind: null, human_authored: true },
    });
    await write("Your appointment on Tuesday is confirmed.");
    expect((await screen.findByTestId("message-sent")).textContent).toContain("Message sent.");
    expect(screen.queryByTestId("message-blocked")).toBeNull();
  });
});

describe("outbox and schedule", () => {
  it("outbox shows rendered text with dir=auto; inbound simulation shows the outcome", async () => {
    signInAs("front_desk");
    mockApi({
      "GET /api/frontdesk/outbox": [{ id: "o1", to_number: "+920000000001", template_key: "booking.appointment_confirmed", rendered_text: "Template text 10 March", created_at: "2031-01-01T08:00:00Z" }],
      "POST /api/frontdesk/sms/inbound": { outcome: "no_live_offer" },
    });
    renderApp("/staff/frontdesk/outbox");
    const text = await screen.findByTestId("outbox-text");
    expect(text.getAttribute("dir")).toBe("auto");
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("From number"), "+920000000001");
    await user.type(screen.getByLabelText("Message"), "YES");
    await user.click(screen.getByRole("button", { name: "Send" }));
    expect((await screen.findByTestId("inbound-outcome")).textContent).toContain("There is no live offer for this number.");
  });

  it("books for a patient: search, choose an open slot, book", async () => {
    signInAs("front_desk");
    const schedule = [
      {
        provider_id: "prov-1",
        provider_name: "Dr Synthetic Ahmed",
        specialty: "general_practice",
        slots: [
          { slot_id: "s-open", starts_at: "2031-03-10T05:00:00Z", ends_at: "2031-03-10T05:15:00Z", status: "open", appointment: null },
          { slot_id: "s-booked", starts_at: "2031-03-10T05:15:00Z", ends_at: "2031-03-10T05:30:00Z", status: "booked", appointment: { id: "a-9", patient_id: "p9", patient_name: "Synthetic Nine", mrn: "SYN-000009", status: "booked" } },
        ],
      },
    ];
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/frontdesk/schedule": schedule,
      "GET /api/frontdesk/patients": [PATIENT],
      "POST /api/frontdesk/appointments": { appointment: { ...APPT, booked_via: "front_desk" }, confirmation: { sent: true, text: "x", sms_sent: true } },
    });
    renderApp("/staff/frontdesk/schedule");
    const user = userEvent.setup();
    expect(await screen.findByText("Synthetic Nine")).toBeTruthy();
    await user.type(screen.getByLabelText("Find a patient", { exact: false }), "Two");
    await user.click(screen.getByRole("button", { name: "Search" }));
    await user.click(await screen.findByTestId("patient-hit"));
    await user.click(screen.getByRole("button", { name: /^Choose .* with Dr Synthetic Ahmed$/ }));
    await user.click(screen.getByRole("button", { name: "Book appointment" }));
    await waitFor(() => expect(screen.getByTestId("fd-notice").textContent).toContain("Appointment booked"));
    expect(calls.find((c) => c.method === "POST" && c.path === "/api/frontdesk/appointments")!.body).toEqual({ patient_id: PATIENT.id, slot_id: "s-open" });
  });

  it("a 401 on a front-desk call shows text, not a crash", async () => {
    signInAs("front_desk");
    mockApi({ "GET /api/frontdesk/waitlist": () => json({ detail: "x" }, 401), ...PUBLIC_ROUTES });
    renderApp("/staff/frontdesk/waitlist");
    expect((await screen.findByRole("alert")).textContent).toContain("Your session has ended.");
  });
});
