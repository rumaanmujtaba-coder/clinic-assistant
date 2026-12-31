import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fmtShort } from "../src/format";
import { I18nProvider } from "../src/i18n/I18nProvider";
import en from "../src/i18n/en.json";
import { MoreMenu } from "../src/components/MoreMenu";
import { groupBy, matches } from "../src/components/useList";
import { weekOf } from "../src/pages/frontdesk/SchedulePage";
import { templateName, words } from "../src/templates";
import { mockApi } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

// UI refresh, stage 3: every list page. Synthetic data only.
afterEach(() => vi.unstubAllGlobals());
beforeEach(() => window.sessionStorage.clear());

const t = (k: string) => (en as Record<string, string>)[k];
const rowsOf = () => screen.getAllByRole("table").flatMap((x) => within(x).getAllByRole("row").slice(1));

describe("list helpers", () => {
  it("dates are short: today, yesterday, tomorrow, weekday, and the year only for another year", () => {
    const now = new Date(2030, 11, 25, 12, 0);
    const at = (y: number, m: number, d: number) => new Date(y, m, d, 17, 1).toISOString();
    expect(fmtShort(at(2030, 11, 25), "en", now)).toEqual({ day: "today", text: "17:01" });
    expect(fmtShort(at(2030, 11, 24), "en", now)).toEqual({ day: "yesterday", text: "17:01" });
    expect(fmtShort(at(2030, 11, 26), "en", now)).toEqual({ day: "tomorrow", text: "17:01" });
    expect(fmtShort(at(2030, 11, 19), "en", now)).toEqual({ day: null, text: "Thu 19 Dec, 17:01" });
    expect(fmtShort(at(2031, 0, 2), "en", now).text).toContain("2031");
    expect(fmtShort("not a date", "en", now)).toEqual({ day: null, text: "not a date" });
  });

  it("search needs every word; a phone number matches with or without its spaces", () => {
    expect(matches("Synthetic Nine SYN-0000514", "nine syn-0000514")).toBe(true);
    expect(matches("Synthetic Nine", "nine ten")).toBe(false);
    expect(matches("+920000000001", "+92 000 0000 001")).toBe(true);
    expect(matches("anything", "  ")).toBe(true);
  });

  it("groups keep the order inside; an unknown group comes last, never lost", () => {
    const g = groupBy(["b1", "x1", "a1", "b2"], (s) => s[0], ["a", "b"]);
    expect(g).toEqual([["a", ["a1"]], ["b", ["b1", "b2"]], ["x", ["x1"]]]);
  });

  it("template keys have plain names; an unknown one keeps its own words", () => {
    expect(templateName("booking.confirmed_sms", t as never)).toBe("Booking confirmed");
    expect(templateName("identity.otp_code", t as never)).toBe("Verification code");
    expect(templateName("some.new_template", t as never)).toBe("Some, new template");
    expect(words("measured")).toBe("Measured");
  });

  it("a week runs from Monday to Sunday, also across a year", () => {
    expect(weekOf("2031-01-01")).toEqual(["2030-12-30", "2030-12-31", "2031-01-01", "2031-01-02", "2031-01-03", "2031-01-04", "2031-01-05"]);
    expect(weekOf("2031-01-05")[0]).toBe("2030-12-30");
  });

  it("the more menu: Escape closes it and gives the focus back; a choice runs once", async () => {
    const onSelect = vi.fn();
    render(<I18nProvider><MoreMenu name="Syn A" items={[{ key: "x", label: "Do it", onSelect }]} /></I18nProvider>);
    const btn = screen.getByRole("button", { name: "More actions: Syn A" });
    await userEvent.click(btn);
    expect(btn.getAttribute("aria-expanded")).toBe("true");
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByRole("button", { name: "Do it" })).toBeNull();
    expect(document.activeElement).toBe(btn);
    await userEvent.click(btn);
    await userEvent.click(screen.getByRole("button", { name: "Do it" }));
    expect(onSelect).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("button", { name: "Do it" })).toBeNull();
  });
});

const WL = (id: string, name: string, extra: object = {}) => ({
  id, specialty: "general_practice", provider_id: "p1", provider_name: "Dr Synthetic Ahmed", earliest: "2031-01-02", latest: "2031-01-09", status: "waiting",
  created_at: "2031-01-01T01:00:00Z", offer: null, patient_id: `p-${id}`, patient_name: name, mrn: `SYN-${id}`, priority: "routine", ...extra,
});

describe("waitlist", () => {
  it("groups by doctor; search and filters apply at once and say how many are shown", async () => {
    signInAs("front_desk");
    mockApi({
      "GET /api/frontdesk/waitlist": [WL("0000514", "Synthetic One"), WL("0000515", "Synthetic Two", { provider_name: "Dr Synthetic Bano", priority: "urgent" }), WL("0000516", "Synthetic Three")],
    });
    renderApp("/staff/frontdesk/waitlist");
    expect(await screen.findByRole("heading", { level: 2, name: /Dr Synthetic Ahmed 2/ })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 2, name: /Dr Synthetic Bano 1/ })).toBeTruthy();
    expect(rowsOf().map((r) => r.textContent).join()).toContain("SYN-0000514");
    await userEvent.type(screen.getByRole("searchbox", { name: "Search by name, MRN or doctor" }), "0000516");
    expect(rowsOf()).toHaveLength(1);
    expect(screen.getByTestId("list-count").textContent).toBe("1 of 3 shown");
    await userEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(rowsOf()).toHaveLength(3);
    await userEvent.click(within(screen.getByRole("group", { name: "Priority" })).getByRole("button", { name: "Urgent" }));
    expect(rowsOf()).toHaveLength(1);
    expect(rowsOf()[0].textContent).toContain("Synthetic Two");
  });

  it("a row opens its details with Enter; Escape closes them and the focus returns to the row", async () => {
    signInAs("front_desk");
    mockApi({ "GET /api/frontdesk/waitlist": [WL("0000514", "Synthetic One")] });
    renderApp("/staff/frontdesk/waitlist");
    await screen.findByRole("table");
    const row = rowsOf()[0];
    row.focus();
    await userEvent.keyboard("{Enter}");
    const panel = screen.getByTestId("wl-detail");
    expect(within(panel).getByRole("heading", { level: 2, name: "Synthetic One" })).toBe(document.activeElement);
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByTestId("wl-detail")).toBeNull();
    expect(document.activeElement).toBe(row);
  });
});

describe("outbox", () => {
  it("shows plain message names by day; the raw key stays in a tooltip; the type filter works", async () => {
    signInAs("front_desk");
    const m = (id: string, template_key: string, created_at: string) => ({ id, to_number: "+920000000001", template_key, rendered_text: `Synthetic ${id}`, created_at });
    mockApi({ "GET /api/frontdesk/outbox": [m("m1", "booking.confirmed_sms", new Date().toISOString()), m("m2", "identity.otp_code", "2020-12-24T12:00:00Z")] });
    renderApp("/staff/frontdesk/outbox");
    expect(await screen.findByRole("heading", { level: 2, name: /^Today 1/ })).toBeTruthy();
    const rows = rowsOf();
    expect(rows[0].textContent).toContain("Booking confirmed");
    const tip = within(rows[0]).getByText("booking.confirmed_sms");
    expect(tip.getAttribute("role")).toBe("tooltip");
    expect(tip.hidden).toBe(true);
    await userEvent.click(within(screen.getByRole("group", { name: "Message type" })).getByRole("button", { name: "Verification code" }));
    expect(rowsOf()).toHaveLength(1);
    expect(rowsOf()[0].textContent).toContain("Synthetic m2");
  });
});

describe("live queue", () => {
  it("a filter never hides the red-flag banner, and there is no way to re-sort the list", async () => {
    signInAs("front_desk");
    mockApi({
      "GET /api/frontdesk/queue": [
        { id: "e1", kind: "escalation", urgency: "emergency", reason_codes: ["rf.synthetic"], patient_id: null, patient_name: null, created_at: "2031-01-01T09:00:00Z", actions: [], acknowledged: false, conversation_id: "c1" },
        { id: "q2", kind: "waitlist_reply", urgency: "info", reason_codes: [], patient_id: null, patient_name: null, created_at: "2031-01-01T09:01:00Z" },
      ],
    });
    renderApp("/staff/frontdesk/queue");
    await screen.findByTestId("redflag-banner");
    await userEvent.type(screen.getByRole("searchbox"), "no such thing");
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getByTestId("list-count").textContent).toBe("0 of 2 shown");
    expect(screen.getByTestId("redflag-banner")).toBeTruthy();
    expect(screen.queryByLabelText("Sort by")).toBeNull();
  });
});

describe("schedule", () => {
  const slot = (id: string, day: string, appointment: object | null) => ({ slot_id: id, starts_at: `${day}T07:00:00Z`, ends_at: `${day}T07:15:00Z`, status: appointment ? "booked" : "open", appointment });
  const api = {
    "GET /api/frontdesk/schedule": (req: { query: URLSearchParams }) => {
      const day = req.query.get("date")!;
      return [{ provider_id: "p1", provider_name: "Dr Synthetic Ahmed", specialty: "general_practice", slots: [
        slot(`a-${day}`, day, { id: `ap-${day}`, patient_id: "p9", patient_name: `Synthetic ${day}`, mrn: "SYN-000009", status: "booked" }), slot(`b-${day}`, day, null),
      ] }];
    },
    "POST /api/frontdesk/appointments": {},
  };

  it("week view reads the seven days, shows each with its counts, and a day opens in day view", async () => {
    signInAs("front_desk");
    const { calls } = mockApi(api as never);
    renderApp("/staff/frontdesk/schedule");
    await screen.findByRole("button", { name: /^Choose / });
    const before = calls.filter((c) => c.path === "/api/frontdesk/schedule").length;
    await userEvent.click(screen.getByRole("button", { name: "Week" }));
    await waitFor(() => expect(screen.getAllByTestId("week-day")).toHaveLength(7));
    expect(new Set(calls.filter((c) => c.path === "/api/frontdesk/schedule").slice(before).map((c) => c.query.get("date"))).size).toBe(7);
    const first = screen.getAllByTestId("week-day")[0];
    expect(first.textContent).toContain("1 booked · 1 open");
    await userEvent.click(within(first).getAllByRole("button")[0]);
    expect(await screen.findByRole("button", { name: /^Choose / })).toBeTruthy();
    expect(screen.queryByTestId("week-day")).toBeNull();
  });

  it("cancelling asks first: nothing is sent until it is confirmed", async () => {
    signInAs("front_desk");
    const { calls } = mockApi(api as never);
    renderApp("/staff/frontdesk/schedule");
    await userEvent.click(await screen.findByRole("button", { name: /Synthetic 2/ }));
    const panel = screen.getByTestId("appt-detail");
    await userEvent.click(within(panel).getByRole("button", { name: /^Cancel appointment for/ }));
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    await userEvent.click(within(panel).getByRole("button", { name: "Yes, cancel" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST").map((c) => c.path)).toEqual([expect.stringMatching(/\/cancel$/)]));
  });
});

describe("triage", () => {
  it("after a level is confirmed the panel closes and no other patient's draft opens", async () => {
    signInAs("nurse");
    const d = (id: string) => ({ id, proposed: "urgent", rationale: [], created_at: "2031-01-01T09:00:00Z", patient: { id: `p-${id}`, name: `Synthetic ${id}`, mrn: `SYN-${id}` }, conversation_id: "c1", open_escalations: [], floor: "routine", answers: {}, complaint: null });
    let done = false;
    const { calls } = mockApi({
      "GET /api/triage/drafts": () => (done ? [d("t2")] : [d("t1"), d("t2")]),
      "POST /api/triage/t1/confirm": () => { done = true; return { id: "t1", urgency: "urgent", changed: false }; },
    });
    renderApp("/staff/clinician/triage");
    await userEvent.click(await screen.findByRole("button", { name: "Review: Synthetic t1" }));
    await userEvent.click(screen.getByRole("button", { name: "Confirm proposed level" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Review: Synthetic t1" })).toBeNull());
    expect(screen.queryByTestId("triage-draft")).toBeNull();
    expect(calls.filter((c) => c.method === "POST")).toHaveLength(1);
  });
});
