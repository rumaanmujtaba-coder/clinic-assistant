import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PUBLIC_ROUTES, json, mockApi } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

// Owner items 2026-12-22: front desk removes a waitlist entry (reason required, staff-only), and
// staff quick replies (closed list of approved templates) in the Live chats composer.
const ENTRY = {
  id: "w1", patient_id: "p1", patient_name: "Syn Patient", mrn: "SYN-000123", priority: "routine",
  specialty: "gp", provider_id: null, provider_name: null, earliest: "2031-01-02", latest: "2031-01-09",
  status: "offered", created_at: "2031-01-01T00:00:00Z", offer: { id: "o1", slot_id: "s1", expires_at: "2031-01-02T04:15:00Z" },
};

describe("front-desk waitlist: remove", () => {
  it("needs a reason, sends it to the server only, and says the offer passed on", async () => {
    signInAs("front_desk");
    let rows = [ENTRY];
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/frontdesk/waitlist": () => rows,
      "POST /api/frontdesk/waitlist/w1/remove": () => {
        rows = [];
        return { id: "w1", status: "removed", removal_id: "r1", offer_withdrawn: true, patient_notified: true, notify_reason_code: null };
      },
    });
    renderApp("/staff/frontdesk/waitlist");
    await userEvent.click(await screen.findByTestId("wl-remove-w1"));
    const form = await screen.findByTestId("wl-remove-form");
    await userEvent.click(within(form).getByRole("button", { name: "Remove from waitlist" }));
    expect(await within(form).findByText("Enter a reason of at least 3 characters.")).toBeTruthy();
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    await userEvent.type(within(form).getByLabelText(/Reason/), "Booked by phone");
    await userEvent.click(within(form).getByRole("button", { name: "Remove from waitlist" }));
    const done = await screen.findByTestId("wl-removed");
    expect(done.textContent).toContain("The patient was told by text message.");
    expect(done.textContent).toContain("passed to the next person");
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ reason: "Booked by phone" });
  });

  it("asks staff to phone the patient when the SMS was not sent", async () => {
    signInAs("front_desk");
    mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/frontdesk/waitlist": [{ ...ENTRY, status: "waiting", offer: null }],
      "POST /api/frontdesk/waitlist/w1/remove": () =>
        json({ id: "w1", status: "removed", removal_id: "r1", offer_withdrawn: false, patient_notified: false, notify_reason_code: "template.not_approved" }),
    });
    renderApp("/staff/frontdesk/waitlist");
    await userEvent.click(await screen.findByTestId("wl-remove-w1"));
    await userEvent.type(screen.getByLabelText(/Reason/), "Duplicate entry");
    await userEvent.click(screen.getByRole("button", { name: "Remove from waitlist" }));
    expect((await screen.findByTestId("wl-removed")).textContent).toContain("Please phone the patient.");
  });
});

describe("live chats: quick replies", () => {
  it("offers the two quick replies while staff own a chat and sends only the template key", async () => {
    signInAs("front_desk");
    const staffView = (extra = {}) => ({ id: "c1", mode: "human", channel: "chat", language: "en", patient: null, escalations: [], messages: [], ...extra });
    const { calls } = mockApi({
      "GET /api/frontdesk/conversations": [{ id: "c1", created_at: "2031-01-01T09:00:00Z", mode: "human", patient_id: null, patient_name: null, mrn: null, last_activity: "2031-01-01T09:00:00Z", urgency: "routine", escalated: false, needs_staff: true }],
      "GET /api/frontdesk/conversations/c1": () => staffView(),
      "POST /api/frontdesk/conversations/c1/messages": () => ({ ...staffView(), status: "blocked", reason_code: "guard.unavailable", block_kind: "unavailable", reason: "The safety check is unavailable." }),
      "POST /api/frontdesk/conversations/c1/quick-replies": () => ({ ...staffView(), status: "sent", reason_code: "pass" }),
    });
    renderApp("/staff/frontdesk/conversations");
    await userEvent.click(within(await screen.findByTestId("conv-list")).getByRole("button"));
    const quick = await screen.findByTestId("quick-replies");
    expect(within(quick).getAllByRole("button").map((b) => b.textContent)).toEqual(["We will call you shortly.", "Please hold. A member of staff will be with you shortly."]);
    await userEvent.type(screen.getByLabelText(/Your message/), "We will call at 3.");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await screen.findByTestId("staff-blocked");
    await userEvent.click(within(screen.getByTestId("quick-replies")).getByRole("button", { name: "We will call you shortly." }));
    await waitFor(() => expect(screen.getByText("Quick reply sent.")).toBeTruthy());
    const post = calls.find((c) => c.path === "/api/frontdesk/conversations/c1/quick-replies")!;
    expect(post.body).toEqual({ key: "staff.quick.call_shortly" });
  });

  // Owner 2026-12-22 (ADR 0032 §7): also on calls, spoken from the approved template audio.
  it("is offered on calls too", async () => {
    signInAs("front_desk");
    mockApi({
      "GET /api/frontdesk/conversations": [{ id: "c1", created_at: "2031-01-01T09:00:00Z", mode: "human", channel: "voice", patient_id: null, patient_name: null, mrn: null, last_activity: "2031-01-01T09:00:00Z", urgency: "routine", escalated: false, needs_staff: true }],
      "GET /api/frontdesk/conversations/c1": { id: "c1", mode: "human", channel: "voice", language: "en", patient: null, escalations: [], messages: [] },
    });
    renderApp("/staff/frontdesk/conversations");
    await userEvent.click(within(await screen.findByTestId("conv-list")).getByRole("button"));
    await screen.findByTestId("conv-mode");
    expect(screen.getByTestId("quick-replies")).toBeTruthy();
  });
});
