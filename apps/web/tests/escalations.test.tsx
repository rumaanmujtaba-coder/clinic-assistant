import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { json, mockApi } from "./apiMock";
import { renderApp, signInAs } from "./helpers";
import { STAFF_NAV } from "../src/layouts/StaffLayout";

afterEach(() => vi.unstubAllGlobals());

// Clinician Escalations page (owner items E-y / E-z): every open escalation in the server's order
// (emergencies first), unverified chats and calls included; view transcript + triage; assign to
// me; close with a written reason; "assigned to me" list and nav badge. Synthetic data only.
const ITEMS = [
  {
    id: "e1", severity: "emergency", reason_codes: ["stroke.face"], source: "rules", channel: "voice",
    raised_at: "2031-01-01T09:30:00Z", patient: null, conversation_ref: "voice:aa", conversation_id: "c1",
    conversation_channel: "voice", assignee: null, assigned_to_me: false, triage: null, floor: "emergency",
  },
  {
    id: "e2", severity: "urgent", reason_codes: ["palpitations"], source: "classifier", channel: "chat",
    raised_at: "2031-01-01T08:00:00Z", patient: { id: "p1", name: "Syn Patient1", mrn: "SYN-001" },
    conversation_ref: "chat:bb", conversation_id: "c2", conversation_channel: "chat",
    assignee: { id: "00000000-0000-4000-8000-000000000004", name: "Clinician" }, assigned_to_me: true,
    triage: { id: "t1", urgency: "urgent", state: "draft", created_at: "2031-01-01T08:01:00Z" }, floor: "urgent",
  },
];
const VIEW = {
  ...ITEMS[0], is_open: true, resolved_at: null, resolution_reason: null, resolved_by: null, language: "ur",
  conversation_escalations: [{ id: "e1", severity: "emergency", reason_codes: ["stroke.face"], raised_at: ITEMS[0].raised_at, is_open: true }],
  triage_results: [],
  messages: [{ id: 1, role: "patient", text: "My face is drooping", template_key: null, created_at: "2031-01-01T09:29:00Z", author: null }],
};

describe("clinician escalations", () => {
  it("lists open escalations in the server's order, unverified + call included, red flag as icon + text", async () => {
    signInAs("clinician");
    mockApi({ "GET /api/escalations/clinician": ITEMS, "GET /api/escalations/assigned/count": { count: 1 } });
    renderApp("/staff/clinician/escalations");
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain("Emergency");
    expect(rows[0].querySelector('[data-kind="redFlag"]')?.textContent).toMatch(/\S/);
    expect(rows[0].textContent).toContain("Phone call");
    expect(rows[0].querySelector('[data-kind="unverified"]')).toBeTruthy();
    expect(rows[1].textContent).toContain("Syn Patient1");
    expect(rows[1].textContent).toContain("You");
    // the nav badge: one assigned to me
    const badge = await screen.findByTestId("nav-assigned-count");
    expect(badge.textContent).toContain("1 assigned to you");
  });

  it("filters to 'assigned to me'", async () => {
    signInAs("clinician");
    mockApi({ "GET /api/escalations/clinician": ITEMS, "GET /api/escalations/assigned/count": { count: 1 } });
    renderApp("/staff/clinician/escalations");
    await screen.findByRole("table");
    await userEvent.click(screen.getByTestId("esc-filter-mine"));
    const rows = within(screen.getByRole("table")).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(1);
    expect(rows[0].textContent).toContain("Syn Patient1");
  });

  it("views the transcript, assigns to me, and closes only with a written reason", async () => {
    signInAs("clinician");
    let closed = false;
    const { calls } = mockApi({
      "GET /api/escalations/clinician": () => (closed ? [ITEMS[1]] : ITEMS),
      "GET /api/escalations/assigned/count": { count: 1 },
      "GET /api/escalations/e1/view": () =>
        closed ? { ...VIEW, is_open: false, resolved_by: "Clinician", resolution_reason: "seen, stroke excluded" } : VIEW,
      "POST /api/escalations/e1/assign": { escalation_id: "e1", assignee_id: "me" },
      "POST /api/escalations/e1/resolve": () => {
        closed = true;
        return { resolution_id: "r1" };
      },
    });
    renderApp("/staff/clinician/escalations");
    await screen.findByRole("table");
    await userEvent.click(screen.getAllByTestId("esc-view")[0]);
    const detail = await screen.findByTestId("esc-detail");
    expect(detail.textContent).toContain("My face is drooping");
    expect(detail.textContent).toContain("Unverified patient");
    await userEvent.click(within(detail).getByRole("button", { name: "Assign to me" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path.endsWith("/assign"))).toBe(true));
    // no reason -> not sent
    await userEvent.click(within(detail).getByRole("button", { name: "Close escalation" }));
    expect(await within(detail).findByText("Write a reason (at least 3 characters).")).toBeTruthy();
    expect(calls.some((c) => c.path.endsWith("/resolve"))).toBe(false);
    await userEvent.type(within(detail).getByLabelText(/Reason for closing/), "seen, stroke excluded");
    await userEvent.click(within(detail).getByRole("button", { name: "Close escalation" }));
    await waitFor(() => expect(calls.some((c) => c.path.endsWith("/resolve"))).toBe(true));
    expect(calls.find((c) => c.path.endsWith("/resolve"))!.body).toEqual({ reason: "seen, stroke excluded" });
    expect((await screen.findByTestId("esc-resolved")).textContent).toContain("Closed by Clinician:");
  });

  it("shows a clear error when the server refuses (e.g. not a clinician)", async () => {
    signInAs("clinician");
    mockApi({ "GET /api/escalations/clinician": () => json({ detail: "forbidden" }, 403) });
    renderApp("/staff/clinician/escalations");
    expect((await screen.findByRole("alert")).textContent).toContain("Your role may not do this.");
  });
});

describe("clinician Patients placeholder", () => {
  it("is not in the menu and its route redirects to Ask the record", async () => {
    expect(STAFF_NAV.clinician.map((i) => i.to)).not.toContain("/staff/clinician/patients");
    signInAs("clinician");
    mockApi({});
    renderApp("/staff/clinician/patients");
    await waitFor(() => expect(screen.getByTestId("location").textContent).toBe("/staff/clinician/qa"));
  });
});
