import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { mockApi } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

// ADR 0030 §8 (owner item 9): read-only front-desk patient lookup, linked from the queues.
const HIT = { id: "p1", name: "Syn Patient", mrn: "SYN-000123", phone: "+923001234567", preferred_language: "ur" };
const VIEW = {
  ...HIT,
  appointments: [{ id: "ap1", starts_at: "2031-01-03T04:00:00Z", provider_name: "Dr Synthetic", status: "booked" }],
  waitlist: [{ id: "w1", specialty: "gp", provider_name: null, earliest: "2031-01-02", latest: "2031-01-09", status: "waiting" }],
};

describe("patient lookup", () => {
  it("searches and shows contact, appointments and waitlist only", async () => {
    signInAs("front_desk");
    const { calls } = mockApi({ "GET /api/frontdesk/lookup": [HIT], "GET /api/frontdesk/lookup/p1": VIEW });
    renderApp("/staff/frontdesk/patients");
    await userEvent.type(await screen.findByTestId("lookup-q"), "SYN-000123");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    const view = await screen.findByTestId("lookup-view");
    expect(view.textContent).toContain("Syn Patient");
    expect(view.textContent).toContain("SYN-000123");
    expect(view.textContent).toContain("+923001234567");
    expect(view.textContent).toContain("Urdu");
    expect(view.textContent).toContain("Dr Synthetic");
    expect(view.textContent).toContain("gp");
    expect(calls.some((c) => c.method === "GET" && c.path.startsWith("/api/frontdesk/lookup"))).toBe(true);
  });

  it("opens a patient from ?id= and says when nothing matches", async () => {
    signInAs("front_desk");
    mockApi({ "GET /api/frontdesk/lookup/p1": VIEW, "GET /api/frontdesk/lookup": [] });
    renderApp("/staff/frontdesk/patients?id=p1");
    expect(await screen.findByTestId("lookup-view")).toBeTruthy();
    await userEvent.type(screen.getByTestId("lookup-q"), "nobody");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(await screen.findByText("No patient found.")).toBeTruthy();
  });

  it("is linked from the callback queue and the live queue", async () => {
    signInAs("front_desk");
    mockApi({
      "GET /api/frontdesk/callbacks": [
        { id: "a1", created_at: "2031-01-01T09:30:00Z", urgency: "review", reason: "book", language: "en", phone: "+923001234567", conversation_id: "c1", patient_id: null, status: "open", status_at: null },
        { id: "a2", created_at: "2031-01-01T09:00:00Z", urgency: "review", reason: "book", language: "en", phone: null, conversation_id: "c2", patient_id: "p1", status: "open", status_at: null },
      ],
      "GET /api/frontdesk/queue": [
        { id: "q1", kind: "voice_staff_requested", urgency: "review", reason_codes: [], patient_id: "p1", patient_name: "Syn Patient", created_at: "2031-01-01T09:00:00Z", conversation_id: "c9", channel: "voice", waiting_staff: true },
      ],
    });
    renderApp("/staff/frontdesk/callbacks");
    const rows = within(await screen.findByRole("table")).getAllByRole("row").slice(1);
    expect(within(rows[0]).getByRole("link", { name: "Find by phone" }).getAttribute("href")).toBe("/staff/frontdesk/patients?q=%2B923001234567");
    expect(within(rows[1]).getByRole("link", { name: "Look up patient" }).getAttribute("href")).toBe("/staff/frontdesk/patients?id=p1");
    await userEvent.click(screen.getByRole("link", { name: "Live queue" }));
    await waitFor(() => expect(screen.getByRole("link", { name: "Syn Patient" }).getAttribute("href")).toBe("/staff/frontdesk/patients?id=p1"));
  });
});
