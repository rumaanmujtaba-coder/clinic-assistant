import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PUBLIC_ROUTES, json, mockApi } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

// Synthetic data only. The server is the authority (clinic.confirm_triage, H02-C1/H02-C2); the
// page must never offer a level below an open escalation and must ask for a reason on a change.
afterEach(() => vi.unstubAllGlobals());
beforeEach(() => window.sessionStorage.clear());

const DRAFT = {
  id: "t1",
  proposed: "urgent",
  rationale: ["escalation_floor.urgent", "severity.severe.onset_today"],
  created_at: "2031-01-01T09:00:00Z",
  patient: null,
  conversation_id: "c1",
  open_escalations: ["urgent"],
  floor: "urgent",
  answers: { onset: "today", severity: "severe", history: "none" },
  complaint: "Synthetic sore throat since this morning",
};

describe("nurse triage console", () => {
  it("never offers a level below the open escalation; confirming sends the proposed level", async () => {
    signInAs("nurse");
    const { calls } = mockApi({
      "GET /api/triage/drafts": [DRAFT],
      "POST /api/triage/t1/confirm": { id: "t1", urgency: "urgent", changed: false },
    });
    renderApp("/staff/clinician/triage");
    await userEvent.click(await screen.findByTestId("triage-open"));
    const card = await screen.findByTestId("triage-draft");
    const select = within(card).getByLabelText("Level") as HTMLSelectElement;
    expect([...select.options].map((o) => o.value)).toEqual(["urgent", "emergency"]);
    expect(within(card).getByTestId("triage-floor").textContent).toContain("Urgent");
    await userEvent.click(within(card).getByRole("button", { name: "Confirm proposed level" }));
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.path).toBe("/api/triage/t1/confirm");
    expect(post.body).toEqual({ urgency: "urgent" });
    expect(await screen.findByText("Saved and recorded in the audit log.")).toBeTruthy();
  });

  it("a change needs a reason; a server refusal is shown, not hidden", async () => {
    signInAs("nurse");
    const { calls } = mockApi({
      "GET /api/triage/drafts": [{ ...DRAFT, proposed: "soon", open_escalations: [], floor: "routine" }],
      "POST /api/triage/t1/confirm": () => json({ detail: "below_escalation_floor" }, 409),
    });
    renderApp("/staff/clinician/triage");
    await userEvent.click(await screen.findByTestId("triage-open"));
    const card = await screen.findByTestId("triage-draft");
    await userEvent.selectOptions(within(card).getByLabelText("Level"), "routine");
    await userEvent.click(within(card).getByRole("button", { name: "Change level" }));
    expect(within(card).getByText("Give a reason for changing the level.")).toBeTruthy();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    await userEvent.type(within(card).getByLabelText("Reason for the change"), "Synthetic: mild, settled");
    await userEvent.click(within(card).getByRole("button", { name: "Change level" }));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ urgency: "routine", reason: "Synthetic: mild, settled" });
    expect(await within(card).findByRole("alert")).toBeTruthy();
  });

  it("T-17: a draft from an unverified chat or call shows Unverified; a later verification links it", async () => {
    signInAs("nurse");
    const linked = { ...DRAFT, id: "t2", patient: { id: "p1", name: "Synthetic Patient", mrn: "MRN-SYN-1", linked_via: "conversation" } };
    mockApi({ "GET /api/triage/drafts": [DRAFT, linked] });
    renderApp("/staff/clinician/triage");
    const open = await screen.findAllByTestId("triage-open");
    expect(screen.queryByTestId("triage-draft")).toBeNull(); // nothing opens by itself
    const rows = within(screen.getByRole("table")).getAllByRole("row").slice(1);
    expect(rows[0].textContent).toContain("Unverified");
    expect(rows[1].textContent).toContain("Synthetic Patient");
    await userEvent.click(open[0]);
    const first = screen.getByTestId("triage-draft");
    expect(within(first).getByTestId("triage-unverified").textContent).toBe("Unverified");
    expect(within(first).queryByTestId("triage-linked")).toBeNull();
    await userEvent.click(open[1]);
    const second = screen.getByTestId("triage-draft");
    expect(within(second).queryByTestId("triage-unverified")).toBeNull();
    expect(within(second).getByText(/Synthetic Patient/)).toBeTruthy();
    expect(within(second).getByTestId("triage-linked")).toBeTruthy();
  });

  it("is not open to the front desk", async () => {
    signInAs("front_desk");
    mockApi({ ...PUBLIC_ROUTES, "GET /api/triage/drafts": [DRAFT] });
    renderApp("/staff/clinician/triage");
    expect(await screen.findByRole("heading", { level: 1 })).toBeTruthy();
    expect(screen.queryByTestId("triage-draft")).toBeNull();
  });
});

describe("chat option buttons", () => {
  it("number buttons send exactly the offered number", async () => {
    const W = { id: 1, role: "assistant", text: "When did this start? Reply 1 for today …", template_key: "intake.onset", created_at: "2031-01-01T09:00:00Z", author: null };
    const view = { id: "c1", mode: "ai", verified: false, language: "en", messages: [W] };
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/chat/status": { assistant: "available" },
      "POST /api/chat/conversations": { token: "chat-tok-9", ...view },
      "POST /api/chat/conversations/current/messages": (req) => {
        const text = (req.body as { text: string }).text;
        return { ...view, new_messages: [], action: text === "sore" ? "intake" : "intake", ui: { kind: "options", options: ["1", "2", "3", "4"] } };
      },
    });
    renderApp("/book/chat");
    await screen.findByText(/When did this start/);
    await userEvent.type(screen.getByLabelText("Your message"), "sore");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    const box = await screen.findByTestId("chat-options");
    const buttons = within(box).getAllByRole("button");
    expect(buttons.map((b) => b.textContent)).toEqual(["1", "2", "3", "4"]);
    await userEvent.click(within(box).getByRole("button", { name: "Option 2" }));
    const sent = calls.filter((c) => c.path === "/api/chat/conversations/current/messages").map((c) => (c.body as { text: string }).text);
    expect(sent).toEqual(["sore", "2"]);
  });
});
