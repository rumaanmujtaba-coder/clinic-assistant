import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mockApi, type Req } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

// Owner items A-8 / A-6 / A-4 (manual testing 2026-12-23). A-8: "Assign to me", "Assign to…" and
// "Close with reason" in every list row AND in the View panel, calling the right API with the
// right body; a written reason is required. A-6: server-side filters are sent as query params.
// A-4: the front desk's "Assign to clinician" asks which clinician (or "Any clinician") and
// sends it. Synthetic data only.
const BASE = {
  source: "rules", channel: "chat", conversation_ref: "chat:aa", conversation_channel: "chat",
  triage: null, floor: "urgent", patient: null, assignee: null, assigned_to_me: false,
};
const ITEMS = [
  { ...BASE, id: "e1", severity: "emergency", reason_codes: ["stroke.face"], raised_at: "2031-01-01T09:30:00Z", conversation_id: "c1" },
  { ...BASE, id: "e2", severity: "urgent", reason_codes: ["palpitations"], raised_at: "2031-01-01T08:00:00Z", conversation_id: "c2", any_clinician: true },
];
const CLINICIANS = [
  { id: "00000000-0000-4000-8000-000000000004", name: "Clinician" },
  { id: "u2", name: "Dr Synthetic Two" },
];
const VIEW = {
  ...ITEMS[0], is_open: true, resolved_at: null, resolution_reason: null, resolved_by: null, language: "en",
  conversation_escalations: [], triage_results: [], messages: [],
};

function routes(extra: Record<string, unknown> = {}) {
  return {
    "GET /api/escalations/clinician": ITEMS,
    "GET /api/escalations/assigned/count": { count: 0 },
    "GET /api/escalations/clinicians": CLINICIANS,
    "GET /api/escalations/e1/view": VIEW,
    "POST /api/escalations/e1/assign": { escalation_id: "e1", assignee_id: "x" },
    "POST /api/escalations/e1/resolve": { resolution_id: "r1" },
    ...extra,
  };
}

const posts = (calls: Req[], suffix: string) => calls.filter((c) => c.method === "POST" && c.path.endsWith(suffix));

async function firstRow() {
  const table = await screen.findByRole("table");
  return within(table).getAllByRole("row").slice(1)[0];
}

describe("A-8: assign and close from the list row", () => {
  it("every row shows View, Assign to me, Assign to… and Close with reason, and 'Any clinician'", async () => {
    signInAs("clinician");
    mockApi(routes());
    renderApp("/staff/clinician/escalations");
    const table = await screen.findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    for (const r of rows) {
      // One main button and a menu with the rest; the menu names whose row it is.
      await userEvent.click(within(r).getByRole("button", { name: "More actions: Unverified patient" }));
      const names = within(r).getAllByRole("button").map((b) => b.textContent);
      expect(names).toEqual(["View", "", "Assign to me", "Assign to…", "Close with reason"]);
      expect(r.querySelector('[role="cell"][data-label="Actions"]')).toBeTruthy();
    }
    expect(rows[1].textContent).toContain("Any clinician");
    expect(rows[0].textContent).toContain("Not assigned");
  });

  it("'Assign to me' posts an empty body", async () => {
    signInAs("clinician");
    const { calls } = mockApi(routes());
    renderApp("/staff/clinician/escalations");
    const row = await firstRow();
    await userEvent.click(within(row).getByRole("button", { name: /^More actions/ }));
    await userEvent.click(within(row).getByRole("button", { name: "Assign to me" }));
    await waitFor(() => expect(posts(calls, "/escalations/e1/assign")).toHaveLength(1));
    expect(posts(calls, "/escalations/e1/assign")[0].body).toEqual({});
  });

  it("'Assign to…' needs a clinician, then posts assignee_id", async () => {
    signInAs("clinician");
    const { calls } = mockApi(routes());
    renderApp("/staff/clinician/escalations");
    const row = await firstRow();
    await userEvent.click(within(row).getByRole("button", { name: /^More actions/ }));
    await userEvent.click(within(row).getByRole("button", { name: "Assign to…" }));
    const form = within(row).getByTestId("esc-row-assign-form");
    await userEvent.click(within(form).getByRole("button", { name: "Assign" }));
    expect(await within(form).findByText("Choose a clinician.")).toBeTruthy();
    expect(posts(calls, "/assign")).toHaveLength(0);
    await waitFor(() => expect(within(form).getAllByRole("option").map((o) => o.textContent)).toContain("Dr Synthetic Two"));
    await userEvent.selectOptions(within(form).getByLabelText(/Clinician/), "u2");
    await userEvent.click(within(form).getByRole("button", { name: "Assign" }));
    await waitFor(() => expect(posts(calls, "/escalations/e1/assign")).toHaveLength(1));
    expect(posts(calls, "/escalations/e1/assign")[0].body).toEqual({ assignee_id: "u2" });
  });

  it("'Close with reason' requires a written reason, then posts it trimmed", async () => {
    signInAs("clinician");
    const { calls } = mockApi(routes());
    renderApp("/staff/clinician/escalations");
    const row = await firstRow();
    await userEvent.click(within(row).getByRole("button", { name: /^More actions/ }));
    await userEvent.click(within(row).getByRole("button", { name: "Close with reason" }));
    const form = within(row).getByTestId("esc-row-close-form");
    await userEvent.type(within(form).getByLabelText(/Reason for closing/), "   ");
    await userEvent.click(within(form).getByRole("button", { name: "Close escalation" }));
    expect(await within(form).findByText("Write a reason (at least 3 characters).")).toBeTruthy();
    expect(posts(calls, "/resolve")).toHaveLength(0);
    await userEvent.type(within(form).getByLabelText(/Reason for closing/), "phoned, safe ");
    await userEvent.click(within(form).getByRole("button", { name: "Close escalation" }));
    await waitFor(() => expect(posts(calls, "/escalations/e1/resolve")).toHaveLength(1));
    expect(posts(calls, "/escalations/e1/resolve")[0].body).toEqual({ reason: "phoned, safe" });
  });
});

describe("A-8: assign and close inside View", () => {
  it("has Assign to me, Assign to… and the close form, calling the same API", async () => {
    signInAs("clinician");
    const { calls } = mockApi(routes());
    renderApp("/staff/clinician/escalations");
    await userEvent.click(within(await firstRow()).getByTestId("esc-view"));
    const detail = await screen.findByTestId("esc-detail");
    expect(within(detail).getByRole("button", { name: "Assign to me" })).toBeTruthy();
    expect(within(detail).getByRole("button", { name: "Close with reason" })).toBeTruthy();
    expect(within(detail).getByRole("button", { name: "Close escalation" })).toBeTruthy();
    await userEvent.click(within(detail).getByRole("button", { name: "Assign to…" }));
    const form = within(detail).getByTestId("esc-detail-assign-form");
    await waitFor(() => expect(within(form).getAllByRole("option")).toHaveLength(3));
    await userEvent.selectOptions(within(form).getByLabelText(/Clinician/), "u2");
    await userEvent.click(within(form).getByRole("button", { name: "Assign" }));
    await waitFor(() => expect(posts(calls, "/escalations/e1/assign")).toHaveLength(1));
    expect(posts(calls, "/escalations/e1/assign")[0].body).toEqual({ assignee_id: "u2" });
    await userEvent.type(within(detail).getByLabelText(/Reason for closing/), "seen in clinic");
    await userEvent.click(within(detail).getByRole("button", { name: "Close escalation" }));
    await waitFor(() => expect(posts(calls, "/escalations/e1/resolve")).toHaveLength(1));
    expect(posts(calls, "/escalations/e1/resolve")[0].body).toEqual({ reason: "seen in clinic" });
  });
});

describe("A-6: filters are sent to the server", () => {
  it("date range, channel, verified and assigned-to become query params; Clear removes them", async () => {
    signInAs("clinician");
    const { calls } = mockApi(routes());
    renderApp("/staff/clinician/escalations");
    await screen.findByRole("table");
    const f = screen.getByTestId("esc-filters");
    const last = () => calls.filter((c) => c.path === "/api/escalations/clinician").at(-1)!.query;
    await userEvent.selectOptions(within(f).getByLabelText("Channel"), "voice");
    await waitFor(() => expect(last().get("channel")).toBe("voice"));
    await userEvent.selectOptions(within(f).getByLabelText("Patient"), "false");
    await waitFor(() => expect(last().get("verified")).toBe("false"));
    await waitFor(() => expect(within(within(f).getByLabelText("Assigned to")).getAllByRole("option")).toHaveLength(5));
    await userEvent.selectOptions(within(f).getByLabelText("Assigned to"), "me");
    await waitFor(() => expect(last().get("assigned")).toBe("me"));
    await userEvent.type(within(f).getByLabelText("Raised from"), "2031-01-01");
    await waitFor(() => expect(last().get("date_from")).toBe("2031-01-01"));
    await userEvent.type(within(f).getByLabelText("Raised to"), "2031-01-31");
    await waitFor(() => expect(last().get("date_to")).toBe("2031-01-31"));
    expect(last().get("channel")).toBe("voice");
    await userEvent.click(within(f).getByRole("button", { name: "Clear filters" }));
    await waitFor(() => expect([...last().keys()]).toEqual([]));
  });
});

describe("A-4: front desk 'Assign to clinician' names a clinician", () => {
  const item = (actions: string[]) => ({
    id: "e1", kind: "escalation", urgency: "emergency", reason_codes: ["rf.chest_pain"], patient_id: null, patient_name: null,
    created_at: "2031-01-01T09:05:00Z", actions, acknowledged: actions.length > 0, conversation_id: "c1",
  });

  it("asks which clinician and sends clinician_id", async () => {
    signInAs("front_desk");
    let acted = false;
    const { calls } = mockApi({
      "GET /api/frontdesk/queue": () => [item(acted ? ["assign_clinician"] : [])],
      "GET /api/escalations/clinicians": CLINICIANS,
      "POST /api/frontdesk/escalations/e1/actions": () => {
        acted = true;
        return { actions: ["assign_clinician"], acknowledged: true, escalation_ids: ["e1"] };
      },
    });
    renderApp("/staff/frontdesk/queue");
    const banner = await screen.findByTestId("redflag-banner");
    await userEvent.click(within(banner).getByRole("button", { name: "Assign to clinician" }));
    // nothing is recorded until a clinician (or "Any clinician") is confirmed
    expect(posts(calls, "/actions")).toHaveLength(0);
    const form = await screen.findByTestId("fd-assign-form");
    await waitFor(() => expect(within(form).getAllByRole("option").map((o) => o.textContent)).toEqual(["Any clinician", "Clinician", "Dr Synthetic Two"]));
    await userEvent.selectOptions(within(form).getByLabelText(/Clinician/), "u2");
    await userEvent.click(within(form).getByRole("button", { name: "Confirm assignment" }));
    await waitFor(() => expect(posts(calls, "/frontdesk/escalations/e1/actions")).toHaveLength(1));
    expect(posts(calls, "/actions")[0].body).toEqual({ action: "assign_clinician", clinician_id: "u2" });
    await waitFor(() => expect(screen.queryByTestId("redflag-banner")).toBeNull());
  });

  it("'Any clinician' sends no clinician_id", async () => {
    signInAs("front_desk");
    const { calls } = mockApi({
      "GET /api/frontdesk/queue": [item([])],
      "GET /api/escalations/clinicians": CLINICIANS,
      "POST /api/frontdesk/escalations/e1/actions": { actions: ["assign_clinician"], acknowledged: true },
    });
    renderApp("/staff/frontdesk/queue");
    const banner = await screen.findByTestId("redflag-banner");
    await userEvent.click(within(banner).getByRole("button", { name: "Assign to clinician" }));
    const form = await screen.findByTestId("fd-assign-form");
    await userEvent.click(within(form).getByRole("button", { name: "Confirm assignment" }));
    await waitFor(() => expect(posts(calls, "/actions")).toHaveLength(1));
    expect(posts(calls, "/actions")[0].body).toEqual({ action: "assign_clinician" });
  });
});
