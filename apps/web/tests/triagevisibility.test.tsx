import { screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mockApi } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

// Triage visibility for the front desk (owner 2026-12-23, ADR 0037).
afterEach(() => vi.unstubAllGlobals());

describe("triage visibility", () => {
  it("Live queue: a level badge (confirmed / proposed) on the conversation's items, server order kept", async () => {
    const items = [
      { id: "e1", kind: "escalation", urgency: "urgent", reason_codes: ["rf.x"], patient_id: null, patient_name: null, created_at: "2031-01-01T09:00:00Z", conversation_id: "c1", triage_level: "urgent", triage_confirmed: true, actions: ["call_patient"], acknowledged: true },
      { id: "a1", kind: "chat_human_requested", urgency: "urgent", reason_codes: [], patient_id: null, patient_name: null, created_at: "2031-01-01T08:00:00Z", conversation_id: "c2", channel: "chat", triage_level: "urgent", triage_confirmed: false },
      { id: "a2", kind: "identity_locked", urgency: "info", reason_codes: [], patient_id: null, patient_name: null, created_at: "2031-01-01T07:00:00Z" },
    ];
    signInAs("front_desk");
    mockApi({ "GET /api/frontdesk/queue": items });
    renderApp("/staff/frontdesk/queue");
    const rows = within(await screen.findByRole("table")).getAllByRole("row").slice(1);
    expect(rows[0].textContent).toContain("Triage: Urgent · confirmed");
    expect(rows[1].textContent).toContain("Triage: Urgent · proposed, not yet confirmed");
    expect(within(rows[2]).queryByTestId("triage-badge")).toBeNull();
    expect(within(rows[1]).getByTestId("triage-badge").getAttribute("data-confirmed")).toBe("false");
  });

  it("Live chats: the badge on the conversation in the list", async () => {
    signInAs("front_desk");
    mockApi({
      "GET /api/frontdesk/conversations": [
        { id: "c1", created_at: "2031-01-01T09:00:00Z", mode: "ai", patient_id: null, patient_name: null, mrn: null, last_activity: "2031-01-01T09:00:00Z", urgency: "none", escalated: false, needs_staff: false, triage: "soon", triage_confirmed: true },
        { id: "c2", created_at: "2031-01-01T08:00:00Z", mode: "ai", patient_id: null, patient_name: null, mrn: null, last_activity: "2031-01-01T08:00:00Z", urgency: "none", escalated: false, needs_staff: false, triage: null, triage_confirmed: false },
      ],
    });
    renderApp("/staff/frontdesk/conversations");
    const list = await screen.findByTestId("conv-list");
    const badges = within(list).getAllByTestId("triage-badge");
    expect(badges).toHaveLength(1);
    expect(badges[0].textContent).toBe("Triage: Soon · confirmed");
  });

  const base = { id: "p1", name: "Syn Patient", mrn: "SYN-000123", phone: null, preferred_language: "en", appointments: [], waitlist: [] };

  it("Patient lookup: the nurse-confirmed level with its time", async () => {
    signInAs("front_desk");
    mockApi({ "GET /api/frontdesk/lookup/p1": { ...base, triage: { level: "urgent", confirmed_at: "2031-01-01T09:00:00Z" } } });
    renderApp("/staff/frontdesk/patients?id=p1");
    expect((await screen.findByTestId("lookup-triage")).textContent).toContain("Triage: Urgent · confirmed");
  });

  it("Patient lookup: 'None confirmed' without a confirmed level", async () => {
    signInAs("front_desk");
    mockApi({ "GET /api/frontdesk/lookup/p1": { ...base, triage: null } });
    renderApp("/staff/frontdesk/patients?id=p1");
    expect((await screen.findByTestId("lookup-triage")).textContent).toBe("None confirmed");
  });
});
