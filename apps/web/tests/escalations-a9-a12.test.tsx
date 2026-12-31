import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mockApi, type Req } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

// A-9 (owner 2026-12-23): the Escalations filters apply as soon as they change (the server gets
// them) and Refresh reloads (list, open View panel), both visibly. A-12: a nurse sees the page,
// views an escalation and assigns it to a named clinician; "Assign to me" and "Close with reason"
// are a clinician's only. Synthetic data only.
const E = (id: string, channel: "chat" | "voice", verified: boolean) => ({
  id,
  severity: "urgent",
  reason_codes: ["palpitations"],
  source: "rules",
  channel,
  raised_at: "2031-01-01T09:30:00Z",
  patient: verified ? { id: "p1", name: "Syn Patient1", mrn: "SYN-001" } : null,
  conversation_ref: `${channel}:${id}`,
  conversation_id: `c-${id}`,
  conversation_channel: channel,
  assignee: null,
  assigned_to_me: false,
  any_clinician: false,
  triage: null,
  floor: "urgent",
});
const ALL = [E("e1", "voice", false), E("e2", "chat", true)];
const VIEW = {
  ...ALL[0],
  is_open: true,
  resolved_at: null,
  resolution_reason: null,
  resolved_by: null,
  language: "en",
  conversation_escalations: [],
  triage_results: [],
  messages: [],
};
const CLIN = [
  { id: "00000000-0000-4000-8000-0000000000c1", name: "Dr Synthetic" },
];

// the fake server applies the channel / verified filters like the real one
function server(req: Req) {
  const ch = req.query.get("channel");
  const v = req.query.get("verified");
  return ALL.filter(
    (e) =>
      (!ch || e.channel === ch) &&
      (v === null || String(e.patient !== null) === v),
  );
}
const listCalls = (calls: Req[]) =>
  calls.filter(
    (c) => c.method === "GET" && c.path === "/api/escalations/clinician",
  );
const rowsShown = () =>
  within(screen.getByRole("table")).getAllByRole("row").slice(1);

describe("A-9: escalation filters and refresh", () => {
  it("applies each filter on change: the server gets it and the list shows the result", async () => {
    signInAs("clinician");
    const { calls } = mockApi({
      "GET /api/escalations/clinician": server,
      "GET /api/escalations/clinicians": CLIN,
      "GET /api/escalations/assigned/count": { count: 0 },
    });
    renderApp("/staff/clinician/escalations");
    await screen.findByRole("table");
    expect(rowsShown()).toHaveLength(2);
    await userEvent.selectOptions(screen.getByTestId("esc-f-channel"), "voice");
    await waitFor(() => expect(rowsShown()).toHaveLength(1));
    expect(listCalls(calls).at(-1)!.query.get("channel")).toBe("voice");
    expect(screen.getByTestId("esc-updated").textContent).toContain(
      "filters on",
    );
    await userEvent.selectOptions(screen.getByTestId("esc-f-channel"), "");
    await userEvent.selectOptions(screen.getByTestId("esc-f-verified"), "true");
    await waitFor(() => expect(rowsShown()).toHaveLength(1));
    expect(rowsShown()[0].textContent).toContain("Syn Patient1");
    expect(listCalls(calls).at(-1)!.query.get("verified")).toBe("true");
    await userEvent.click(screen.getByTestId("esc-f-clear"));
    await waitFor(() => expect(rowsShown()).toHaveLength(2));
    expect(listCalls(calls).at(-1)!.query.toString()).toBe("");
  });

  it("sends the date range and the assignee to the server", async () => {
    signInAs("clinician");
    const { calls } = mockApi({
      "GET /api/escalations/clinician": server,
      "GET /api/escalations/clinicians": CLIN,
      "GET /api/escalations/assigned/count": { count: 0 },
    });
    renderApp("/staff/clinician/escalations");
    await screen.findByRole("table");
    await userEvent.type(screen.getByTestId("esc-f-from"), "2031-01-01");
    await userEvent.selectOptions(
      screen.getByTestId("esc-f-assigned"),
      "unassigned",
    );
    await waitFor(() => {
      const q = listCalls(calls).at(-1)!.query;
      expect(q.get("date_from")).toBe("2031-01-01");
      expect(q.get("assigned")).toBe("unassigned");
    });
  });

  it("Refresh reloads the list and the open View panel, and says when", async () => {
    signInAs("clinician");
    let n = 1;
    const { calls } = mockApi({
      "GET /api/escalations/clinician": () => ALL.slice(0, n),
      "GET /api/escalations/clinicians": CLIN,
      "GET /api/escalations/assigned/count": { count: 0 },
      "GET /api/escalations/e1/view": VIEW,
    });
    renderApp("/staff/clinician/escalations");
    await screen.findByRole("table");
    expect(rowsShown()).toHaveLength(1);
    await userEvent.click(screen.getAllByTestId("esc-view")[0]);
    await screen.findByTestId("esc-detail");
    const views = () =>
      calls.filter((c) => c.path === "/api/escalations/e1/view").length;
    const before = { list: listCalls(calls).length, view: views() };
    n = 2; // a new escalation arrived
    await userEvent.click(screen.getByTestId("esc-refresh"));
    await waitFor(() => expect(rowsShown()).toHaveLength(2));
    expect(listCalls(calls).length).toBeGreaterThan(before.list);
    await waitFor(() => expect(views()).toBeGreaterThan(before.view));
    expect(screen.getByTestId("esc-updated").textContent).toMatch(
      /Updated .* 2 shown/,
    );
  });

  it("a late answer to an older filter never overwrites the newer one", async () => {
    signInAs("clinician");
    let release: (() => void) | null = null;
    mockApi({
      "GET /api/escalations/clinician": async (req: Req) => {
        if (req.query.get("channel") === "voice")
          await new Promise<void>((r) => (release = r));
        return server(req);
      },
      "GET /api/escalations/clinicians": CLIN,
      "GET /api/escalations/assigned/count": { count: 0 },
    });
    renderApp("/staff/clinician/escalations");
    await screen.findByRole("table");
    await userEvent.selectOptions(screen.getByTestId("esc-f-channel"), "voice"); // slow
    await userEvent.selectOptions(screen.getByTestId("esc-f-channel"), "chat"); // fast
    await waitFor(() =>
      expect(rowsShown()[0]?.textContent).toContain("Syn Patient1"),
    );
    await waitFor(() => expect(release).not.toBeNull());
    release!();
    await new Promise((r) => setTimeout(r, 20));
    expect(rowsShown()).toHaveLength(1);
    expect(rowsShown()[0].textContent).toContain("Syn Patient1"); // still the chat result
  });
});

describe("A-12: nurses on the Escalations page", () => {
  it("a nurse sees the list, views, and assigns to a named clinician; never closes", async () => {
    signInAs("nurse");
    const { calls } = mockApi({
      "GET /api/escalations/clinician": ALL,
      "GET /api/escalations/clinicians": CLIN,
      "GET /api/escalations/e1/view": VIEW,
      "POST /api/escalations/e1/assign": {
        escalation_id: "e1",
        assignee_id: CLIN[0].id,
      },
    });
    renderApp("/staff/clinician/escalations");
    expect(
      await screen.findByRole("link", { name: /Escalations/ }),
    ).toBeTruthy();
    await screen.findByRole("table");
    expect(rowsShown()).toHaveLength(2);
    expect(screen.getByTestId("esc-nurse-intro")).toBeTruthy();
    expect(screen.queryByTestId("esc-filter-mine")).toBeNull();
    expect(screen.queryByTestId("esc-row-assign-me")).toBeNull();
    expect(screen.queryByTestId("esc-row-close-open")).toBeNull();
    await userEvent.click(screen.getAllByTestId("esc-view")[0]);
    await screen.findByTestId("esc-detail");
    expect(screen.queryByTestId("esc-detail-close-form")).toBeNull();
    expect(screen.queryByTestId("esc-detail-close-open")).toBeNull();
    expect(screen.getByTestId("esc-nurse-note")).toBeTruthy();
    await userEvent.click(screen.getByTestId("esc-detail-assign-to"));
    await userEvent.selectOptions(
      within(screen.getByTestId("esc-detail-assign-form")).getByRole(
        "combobox",
      ),
      CLIN[0].id,
    );
    await userEvent.click(
      within(screen.getByTestId("esc-detail-assign-form")).getByRole("button", {
        name: /Assign/,
      }),
    );
    await waitFor(() =>
      expect(
        calls.some(
          (c) => c.method === "POST" && c.path === "/api/escalations/e1/assign",
        ),
      ).toBe(true),
    );
    const post = calls.find(
      (c) => c.method === "POST" && c.path === "/api/escalations/e1/assign",
    )!;
    expect(post.body).toEqual({ assignee_id: CLIN[0].id });
    expect(calls.some((c) => c.path.endsWith("/resolve"))).toBe(false);
  });

  it("a clinician still has Assign to me and Close with reason", async () => {
    signInAs("clinician");
    mockApi({
      "GET /api/escalations/clinician": ALL,
      "GET /api/escalations/clinicians": CLIN,
      "GET /api/escalations/assigned/count": { count: 0 },
    });
    renderApp("/staff/clinician/escalations");
    await screen.findByRole("table");
    const more = screen.getAllByTestId("esc-row-more");
    expect(more).toHaveLength(2);
    for (const b of more) {
      await userEvent.click(b);
      expect(screen.getAllByTestId("esc-row-assign-me")).toHaveLength(1);
      expect(screen.getAllByTestId("esc-row-close-open")).toHaveLength(1);
    }
    expect(screen.queryByTestId("esc-nurse-intro")).toBeNull();
  });
});
