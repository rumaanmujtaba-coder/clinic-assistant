import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { I18nProvider } from "../src/i18n/I18nProvider";
import { ThemeProvider } from "../src/theme/ThemeProvider";
import { ThemeMenu } from "../src/components/Toggles";
import { PALETTE_KEY, applyPalette, loadPalette, setPalette } from "../src/theme/palette";
import { APPT, PUBLIC_ROUTES, SLOT, json, mockApi } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

// UI refresh 2: colour themes, home pages, "Go to". Synthetic data only.
beforeEach(() => {
  window.sessionStorage.clear();
  window.localStorage.clear();
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  act(() => applyPalette("ocean"));
});

const esc = (id: string, urgency: string, extra: object = {}) => ({ id, kind: "escalation", urgency, reason_codes: ["rf.synthetic"], patient_id: "x1", patient_name: "Synthetic Patient A", created_at: "2031-01-01T01:00:00Z", actions: [], acknowledged: true, conversation_id: "c1", ...extra });
const DESK = {
  "GET /api/frontdesk/queue": [esc("q1", "emergency"), esc("q2", "urgent"), esc("q3", "review", { conversation_id: "c9" })],
  "GET /api/frontdesk/conversations": [
    { id: "c1", mode: "ai", patient_name: "Synthetic Patient A", urgency: "emergency", escalated: true, needs_staff: true, last_activity: "2031-01-01T01:00:00Z" },
    { id: "c2", mode: "ai", patient_name: null, urgency: "routine", escalated: false, needs_staff: false, last_activity: "2031-01-01T01:00:00Z" },
    { id: "c3", mode: "ai", patient_name: null, urgency: "routine", escalated: true, needs_staff: true, ended: true, last_activity: "2031-01-01T01:00:00Z" },
  ],
  "GET /api/frontdesk/callbacks": [{ id: "k1", created_at: "2031-01-01T01:00:00Z", urgency: "info", reason: "book", language: "en", phone: null, conversation_id: null, patient_id: null, status: "open", status_at: null }],
  "GET /api/frontdesk/schedule": [],
  "GET /api/frontdesk/waitlist": [],
  "GET /api/frontdesk/outbox": [],
};

describe("colour theme", () => {
  it("Ocean is the default; a choice is remembered in this browser; an unknown value falls back to Ocean", () => {
    expect(loadPalette()).toBe("ocean");
    setPalette("lilac");
    expect(document.documentElement.getAttribute("data-palette")).toBe("lilac");
    expect(loadPalette()).toBe("lilac");
    window.localStorage.setItem(PALETTE_KEY, "neon");
    expect(loadPalette()).toBe("ocean");
  });

  it("still works when storage is blocked", () => {
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    expect(loadPalette()).toBe("ocean");
    expect(() => setPalette("lagoon")).not.toThrow();
    expect(document.documentElement.getAttribute("data-palette")).toBe("lagoon");
  });

  it("the theme menu offers light / dark and the three colours; Escape closes it and returns the focus", async () => {
    render(<I18nProvider><ThemeProvider userId={null}><ThemeMenu /></ThemeProvider></I18nProvider>);
    const user = userEvent.setup();
    const btn = screen.getByRole("button", { name: "Theme" });
    await user.click(btn);
    await user.click(screen.getByRole("button", { name: "Lilac" }));
    expect(screen.getByRole("button", { name: "Lilac" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "Ocean" }).getAttribute("aria-pressed")).toBe("false");
    await user.click(screen.getByRole("button", { name: "Dark" }));
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("button", { name: "Lilac" })).toBeNull();
    expect(document.activeElement).toBe(btn);
  });
});

describe("front-desk home", () => {
  it("counts red flags once per conversation, leaves out review items and ended chats, and links to the full pages", async () => {
    signInAs("front_desk");
    mockApi(DESK);
    renderApp("/staff/frontdesk/home");
    const flags = await screen.findByTestId("w-flags");
    await waitFor(() => expect(flags.querySelector(".widget__count")?.textContent).toBe("1"));
    expect(within(flags).getByText("Red flag")).toBeTruthy();
    expect(within(flags).getByRole("link").getAttribute("href")).toBe("/staff/frontdesk/queue");
    expect(screen.getByTestId("w-chats").querySelector(".widget__count")?.textContent).toBe("1");
    const nav = screen.getByRole("navigation");
    expect(await within(nav).findByTestId("nav-red-flag")).toBeTruthy();
  });

  it("an unhandled red flag shows its full alert here too", async () => {
    signInAs("front_desk");
    mockApi({ ...DESK, "GET /api/frontdesk/queue": [esc("q1", "emergency", { acknowledged: false })] });
    renderApp("/staff/frontdesk/home");
    expect((await screen.findByRole("alert")).textContent).toContain("⚠");
  });

  it("a list that cannot be read says so and never shows 0", async () => {
    signInAs("front_desk");
    mockApi({ ...DESK, "GET /api/frontdesk/queue": () => json({}, 500) });
    renderApp("/staff/frontdesk/home");
    const flags = await screen.findByTestId("w-flags");
    await within(flags).findByText(/could not be loaded/);
    expect(flags.querySelector(".widget__count")).toBeNull();
    expect(flags.textContent).not.toContain("No open red flags");
  });
});

describe("clinical home", () => {
  it("a nurse sees triage and all escalations, and nothing clinician-only is requested", async () => {
    signInAs("nurse");
    const { calls } = mockApi({ "GET /api/triage/drafts": [], "GET /api/escalations/clinician": [] });
    renderApp("/staff/clinician/home");
    await screen.findByText("No triage proposals are waiting.");
    expect(screen.queryByTestId("w-reviews")).toBeNull();
    expect(calls.some((c) => c.path.includes("/reviews") || c.path.includes("/assigned"))).toBe(false);
  });
});

describe("patient home", () => {
  it("a specialty chip starts the search with that specialty; without a session nothing personal is requested", async () => {
    const { calls } = mockApi(PUBLIC_ROUTES);
    renderApp("/book");
    await userEvent.click(await screen.findByRole("button", { name: "Dermatology (skin)" }));
    expect((screen.getByLabelText("Specialty") as HTMLSelectElement).value).toBe("dermatology");
    await waitFor(() => expect(calls.some((c) => c.path === "/api/public/slots" && c.query.get("specialty") === "dermatology")).toBe(true));
    expect(calls.some((c) => c.path.startsWith("/api/patient/"))).toBe(false);
  });

  it("shows the next appointment and a message COUNT (never 'unread'), and does not read visit summaries (that is recorded as shown)", async () => {
    window.sessionStorage.setItem("clinic.patient.session.v1", "pt-1");
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/patient/appointments": [{ ...APPT, id: "old", status: "cancelled" }, APPT],
      "GET /api/patient/waitlist": [],
      "GET /api/patient/messages": [1, 2, 3].map((n) => ({ id: `m${n}`, body: "Synthetic.", created_at: SLOT.starts_at })),
    });
    renderApp("/book");
    const home = await screen.findByTestId("patient-home");
    expect(await within(home).findByText("Messages · 3")).toBeTruthy();
    expect(home.textContent).not.toMatch(/unread/i);
    expect(within(home).getByRole("link", { name: "Change or cancel" })).toBeTruthy();
    expect(calls.some((c) => c.path.includes("visit-summaries"))).toBe(false);
  });
});

describe("Go to (Ctrl+K)", () => {
  it("lists only this role's pages, moves with the arrow keys and opens with Enter", async () => {
    signInAs("clinician");
    mockApi({});
    renderApp("/staff/clinician/qa");
    await screen.findByRole("navigation");
    const user = userEvent.setup();
    await user.keyboard("{Control>}k{/Control}");
    const box = screen.getByRole("combobox");
    expect(screen.queryByRole("option", { name: "Live queue" })).toBeNull();
    await user.type(box, "tri");
    expect(screen.getByRole("option", { name: "Triage" }).getAttribute("aria-selected")).toBe("true");
    await user.keyboard("{Enter}");
    expect(screen.getByTestId("location").textContent).toBe("/staff/clinician/triage");
    expect(screen.queryByRole("combobox")).toBeNull();
  });

  it("offers the existing patient lookup to the front desk; '?' does nothing while typing and can be turned off", async () => {
    signInAs("front_desk");
    mockApi(DESK);
    renderApp("/staff/frontdesk/home");
    await screen.findByTestId("w-flags");
    const user = userEvent.setup();
    await user.keyboard("?");
    await user.click(await screen.findByRole("checkbox"));
    await user.click(screen.getByRole("button", { name: "Close" }));
    await user.keyboard("?");
    expect(screen.queryByRole("checkbox")).toBeNull();
    await user.click(screen.getByRole("button", { name: /Go to/ }));
    await user.type(screen.getByRole("combobox"), "SYN-000001");
    expect(screen.getByRole("option", { name: "Look up patient “SYN-000001”" })).toBeTruthy();
  });
});
