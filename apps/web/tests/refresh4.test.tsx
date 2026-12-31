import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { SeverityPill, severityTone } from "../src/components/StatusBadge";
import { StatRow } from "../src/components/StatRow";
import { I18nProvider } from "../src/i18n/I18nProvider";
import { mockApi, PUBLIC_ROUTES } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

// UI refresh 4. Synthetic data only.
afterEach(() => vi.unstubAllGlobals());
beforeEach(() => window.sessionStorage.clear());

const ago = (min: number) => new Date(Date.now() - min * 60_000).toISOString();
const rowsOf = () => screen.getAllByRole("table").flatMap((x) => within(x).getAllByRole("row").slice(1));
const stat = (key: string) => document.querySelector<HTMLElement>(`[data-stat="${key}"]`)!;
const q = (id: string, kind: string, urgency: string, min: number, extra: object = {}) => ({ id, kind, urgency, reason_codes: [], patient_id: null, patient_name: `Synthetic ${id}`, created_at: ago(min), ...extra });

describe("severity", () => {
  it("red is for an emergency and for an urgent escalation only", () => {
    expect([severityTone("emergency"), severityTone("urgent", true), severityTone("urgent"), severityTone("review", true), severityTone("info")]).toEqual(["flag", "flag", "warning", "review", "none"]);
    render(<I18nProvider><SeverityPill level="urgent" /><SeverityPill level="brand_new" /></I18nProvider>);
    expect(screen.getByText("Urgent").parentElement!.className).toContain("badge--warning");
    expect(screen.getByText("Info")).toBeTruthy(); // an unknown level is still named
  });

  it("the accent never colours a status, an alert or a stripe", () => {
    const css = ["components/components.css", "components/app.css", "pages/pages.css", "components/alerts/redflag.css", "patient/call/heard.css"].map((f) => readFileSync(join(__dirname, "..", "src", f), "utf8")).join("\n");
    const using = [...css.matchAll(/([^{}]+)\{[^{}]*--color-(?:on-)?cta[^{}]*\}/g)].map((m) => m[1].trim());
    expect(using.length).toBeGreaterThan(8);
    for (const sel of using) expect(sel).not.toMatch(/badge|alert|redflag|red-tile|data-tone|note|toast|turn/);
  });
});

describe("summary figures", () => {
  it("a figure of 0 cannot be pressed; one without an action is plain text", () => {
    render(<I18nProvider><StatRow label="Synthetic" items={[{ key: "a", icon: "flag", label: "None", n: 0, onClick: vi.fn() }, { key: "b", icon: "flag", label: "Some", n: 2, pressed: false, onClick: vi.fn() }, { key: "c", icon: "flag", label: "Only text", n: 5 }]} /></I18nProvider>);
    expect(screen.getAllByRole("button").map((b) => b.textContent)).toEqual([" 2 Some"]);
  });
});

describe("live queue", () => {
  const items = [
    q("e1", "escalation", "emergency", 5, { reason_codes: ["rf.chest_pain"], conversation_id: "c1", channel: "chat", acknowledged: false, actions: [] }),
    q("e2", "escalation", "urgent", 3 * 24 * 60, { reason_codes: ["head_injury"], conversation_id: "c2", channel: "voice", acknowledged: true, actions: ["call_patient"] }),
    q("v1", "voice_staff_requested", "review", 2 * 24 * 60, { conversation_id: "c3", channel: "voice", waiting_staff: true }),
  ];

  it("figures filter the list but never the banner; older red flags are in view and counted in the heading", async () => {
    signInAs("front_desk");
    mockApi({ "GET /api/frontdesk/queue": items });
    renderApp("/staff/frontdesk/queue");
    await screen.findByTestId("redflag-banner");
    const older = screen.getByRole("heading", { level: 2, name: /^Older/ });
    expect(older.textContent).toContain("⚠1");
    expect(rowsOf()).toHaveLength(3);
    expect(rowsOf().some((r) => r.textContent!.includes("waiting 3 days"))).toBe(true);
    expect(["flags", "staff", "review", "longest", "chat", "call"].map((k) => stat(k).querySelector(".stat__n")!.textContent)).toEqual(["2", "1", "1", "3 days", "1", "2"]);
    await userEvent.click(within(stat("staff")).getByRole("button"));
    expect(rowsOf()).toHaveLength(1);
    expect(screen.getByTestId("list-count").textContent).toBe("1 of 3 shown");
    expect(screen.getByTestId("redflag-banner")).toBeTruthy();
    await userEvent.click(within(stat("staff")).getByRole("button")); // off again
    expect(rowsOf()).toHaveLength(3);
  });

  it("the row menu records the same audited action as the banner", async () => {
    signInAs("front_desk");
    const { calls } = mockApi({ "GET /api/frontdesk/queue": [items[1]], "POST /api/frontdesk/escalations/e2/actions": { actions: ["take_over"], acknowledged: true }, "POST /api/frontdesk/conversations/c2/takeover": {} });
    renderApp("/staff/frontdesk/queue");
    await userEvent.click(await screen.findByRole("button", { name: "More actions: Synthetic e2" }));
    await userEvent.click(screen.getByRole("button", { name: "Take over" }));
    await waitFor(() => expect(calls.filter((c) => c.method === "POST").map((c) => c.path)).toEqual(["/api/frontdesk/escalations/e2/actions", "/api/frontdesk/conversations/c2/takeover"]));
    expect(calls.find((c) => c.method === "POST")!.body).toMatchObject({ action: "take_over" });
  });
});

describe("callbacks", () => {
  it("overdue = still waiting from an earlier day; a finished one is not", async () => {
    signInAs("front_desk");
    const cb = (id: string, min: number, status: string, urgency = "info") => ({ id, created_at: ago(min), urgency, reason: "book", language: "en", phone: "+920000000001", conversation_id: null, patient_id: null, status, status_at: null });
    mockApi({ "GET /api/frontdesk/callbacks": [cb("k1", 0, "open", "emergency"), cb("k2", 3000, "open"), cb("k3", 3000, "done")] });
    renderApp("/staff/frontdesk/callbacks");
    await waitFor(() => expect(stat("overdue")).toBeTruthy());
    expect(["emergency", "open", "overdue"].map((k) => stat(k).querySelector(".stat__n")!.textContent)).toEqual(["1", "2", "1"]);
    await userEvent.click(within(screen.getByRole("group", { name: "View" })).getByRole("button", { name: "List" }));
    expect(screen.getAllByRole("table")).toHaveLength(1);
  });
});

describe("SMS outbox: pretend a patient replied", () => {
  it("picks a recent number, a quick button only fills the message in, and Send uses the same endpoint", async () => {
    signInAs("front_desk");
    const m = (id: string, to: string, min: number) => ({ id, to_number: to, template_key: "booking.confirmed_sms", rendered_text: `Synthetic ${id}`, created_at: ago(min) });
    const { calls } = mockApi({ "GET /api/frontdesk/outbox": [m("m1", "+920000000001", 50), m("m2", "+920000000002", 5), m("m3", "+920000000001", 90)], "POST /api/frontdesk/sms/inbound": { outcome: "accepted" } });
    renderApp("/staff/frontdesk/outbox");
    const picker = (await screen.findByLabelText("Recent recipients")) as HTMLSelectElement;
    expect([...picker.options].slice(1).map((o) => o.value)).toEqual(["+920000000002", "+920000000001"]); // newest first, each once
    await userEvent.selectOptions(picker, "+920000000001");
    expect((screen.getByLabelText("From number") as HTMLInputElement).value).toBe("+920000000001");
    await userEvent.click(screen.getByRole("button", { name: "1 — accept offer" }));
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect((await screen.findByTestId("inbound-outcome")).textContent).toContain("accepted a live waitlist offer");
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ from_number: "+920000000001", body: "1" });
  });
});

describe("waitlist", () => {
  it("'Add a patient' opens the form beside the list; the home page's quick action opens it at once", async () => {
    signInAs("front_desk");
    mockApi({ ...PUBLIC_ROUTES, "GET /api/frontdesk/waitlist": [] });
    const first = renderApp("/staff/frontdesk/waitlist");
    expect(screen.queryByTestId("wl-add")).toBeNull();
    await userEvent.click(await screen.findByTestId("wl-add-open"));
    expect(within(screen.getByTestId("wl-add")).getByRole("button", { name: "Add to waitlist" })).toBeTruthy();
    first.unmount();
    renderApp("/staff/frontdesk/waitlist?add=1");
    expect(await screen.findByTestId("wl-add")).toBeTruthy();
  });

  it("a list that cannot be read shows no figures (never a reassuring 0)", async () => {
    signInAs("front_desk");
    mockApi({ ...PUBLIC_ROUTES, "GET /api/frontdesk/waitlist": () => Response.json({}, { status: 500 }) });
    renderApp("/staff/frontdesk/waitlist");
    await screen.findByRole("alert");
    expect(screen.queryByTestId("stats")).toBeNull();
  });
});

describe("clinical home", () => {
  it("red flags say who has them; View opens that escalation; no Take over (a front-desk action)", async () => {
    signInAs("clinician");
    const e = (id: string, assignee: object | null) => ({ id, severity: "emergency", reason_codes: ["head_injury"], source: "rules", channel: "chat", raised_at: ago(id === "x1" ? 5 : 90), patient: null, conversation_ref: null, conversation_id: id, conversation_channel: "chat", assignee, assigned_to_me: false, triage: null, floor: "emergency" });
    mockApi({ "GET /api/escalations/clinician": [e("x1", null), e("x2", { id: "d1", name: "Dr Synthetic Bano" })], "GET /api/triage/drafts": [], "GET /api/reviews": { items: [] } });
    renderApp("/staff/clinician/home");
    const tile = await screen.findByRole("alert");
    expect(tile.textContent).toContain("2 open · 1 not assigned yet");
    await userEvent.click(within(tile).getByRole("button", { name: "Red flags open" }));
    const list = screen.getByTestId("w-open-list");
    expect(list.textContent).toContain("Not assigned yet — waiting for a clinician to close");
    expect(list.textContent).toContain("Assigned to Dr Synthetic Bano — waiting for a clinician to close");
    expect(within(list).queryByRole("button", { name: /Take over/ })).toBeNull();
    expect(within(list).getAllByRole("link", { name: /^View/ })[0].getAttribute("href")).toBe("/staff/clinician/escalations?open=x1");
  });
});
