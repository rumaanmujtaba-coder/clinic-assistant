import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import en from "../src/i18n/en.json";
import { CallSession } from "../src/patient/call/callClient";
import { groupEscalations } from "../src/pages/frontdesk/escalationGroups";
import { PUBLIC_ROUTES, mockApi } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

// ADR 0040 and the owner's findings of 2026-12-24 (L-1, L-2, L-3). Synthetic data only.
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
beforeEach(() => window.sessionStorage.clear());

const esc = (id: string, urgency: string, reason_codes: string[], conversation_id: string | null, acknowledged = false) => ({
  id, kind: "escalation", urgency, reason_codes, patient_id: null, patient_name: null,
  created_at: "2031-01-01T09:05:00Z", actions: acknowledged ? ["call_patient"] : [], acknowledged, conversation_id,
});

describe("L-2 / L-3: live queue escalations", () => {
  it("one red-flag banner and one row per conversation with all its reasons; an action covers each escalation", async () => {
    signInAs("front_desk");
    let done = false;
    const { calls } = mockApi({
      "GET /api/frontdesk/queue": () => [esc("e1", "emergency", ["cardiac_chest_pain"], "c1", done), esc("e2", "emergency", ["classifier.cardiac_chest_pain"], "c1", done)],
      "POST /api/frontdesk/escalations/e1/actions": { actions: ["call_patient"], acknowledged: true },
      "POST /api/frontdesk/escalations/e2/actions": () => {
        done = true;
        return { actions: ["call_patient"], acknowledged: true };
      },
    });
    renderApp("/staff/frontdesk/queue");
    const banner = await screen.findByTestId("redflag-banner");
    expect(screen.getAllByTestId("redflag-banner")).toHaveLength(1);
    // One plain-language reason for both codes; the codes themselves are in the tooltip.
    expect(banner.textContent).toContain("Red flag: Chest pain (possible heart problem)");
    expect(banner.textContent!.match(/Chest pain/g)).toHaveLength(1);
    expect(within(banner).getByRole("tooltip", { hidden: true }).textContent).toBe("cardiac_chest_pain, classifier.cardiac_chest_pain");
    expect(within(screen.getByRole("table")).getAllByRole("row")).toHaveLength(2); // header + one
    await userEvent.click(within(banner).getByRole("button", { name: "Call patient" }));
    await waitFor(() => expect(screen.queryByTestId("redflag-banner")).toBeNull());
    expect(calls.filter((c) => c.method === "POST").map((c) => c.path)).toEqual(["/api/frontdesk/escalations/e1/actions", "/api/frontdesk/escalations/e2/actions"]);
  });

  it("a nurse-review reason says 'Needs review', never 'Red flag', and still needs an action", async () => {
    signInAs("front_desk");
    mockApi({ "GET /api/frontdesk/queue": [esc("e1", "review", ["stroke_signs.negated"], "c1"), esc("e2", "review", ["inbound.unsafe", "health.classifier_symptoms"], "c2")] });
    renderApp("/staff/frontdesk/queue");
    const banners = await screen.findAllByTestId("review-banner");
    expect(banners).toHaveLength(2);
    expect(banners[0].textContent).toContain("Needs review: Mentioned, but patient says no: stroke signs");
    expect(within(banners[0]).getByRole("tooltip", { hidden: true }).textContent).toBe("stroke_signs.negated");
    expect(within(banners[0]).getAllByRole("button").map((b) => b.textContent)).toEqual(["Take over", "Assign to clinician", "Call patient"]);
    expect(screen.queryByTestId("redflag-banner")).toBeNull();
    expect(screen.queryByText("Red flag")).toBeNull();
  });

  it("a red flag wins in a mixed conversation; review reasons are named as such; no conversation = no grouping", () => {
    const e = (id: string, severity: "urgent" | "review", code: string, c: string | null) => ({ id, severity, reason_codes: [code], patient: null, raised_at: "2031-01-01T09:00:00Z", conversation_id: c });
    const [g, a, b] = groupEscalations([e("1", "review", "x.negated", "c1"), e("2", "urgent", "y", "c1"), e("3", "review", "z", null), e("4", "review", "z", null)]);
    expect(g).toMatchObject({ ids: ["1", "2"], severity: "urgent", redFlag: true, reasons: ["y"], reviewReasons: ["x.negated"] });
    expect([a.ids, b.ids]).toEqual([["3"], ["4"]]);
  });
});

describe("L-1: live chats", () => {
  const row = (id: string, over: object = {}) => ({ id, mode: "ai", channel: "chat", created_at: "2031-01-01T09:00:00Z", patient_id: null, patient_name: id, mrn: null, last_activity: "2031-01-01T09:00:00Z", urgency: "none", escalated: false, needs_staff: false, ended: false, ended_reason: null, ...over });
  it("ended chats are hidden until 'Show ended', which says how many have an open escalation", async () => {
    signInAs("front_desk");
    mockApi({ "GET /api/frontdesk/conversations": [row("Active A"), row("Ended B", { ended: true, ended_reason: "idle", urgency: "emergency", escalated: true }), row("Ended C", { ended: true, ended_reason: "idle" })] });
    renderApp("/staff/frontdesk/conversations");
    const list = await screen.findByTestId("conv-list");
    expect(within(list).getAllByRole("button")).toHaveLength(1);
    const toggle = screen.getByTestId("conv-show-ended");
    expect(toggle.closest("label")!.textContent).toBe("Show ended (2) · 1 with an open escalation (see Escalations)");
    await userEvent.click(toggle);
    expect(within(screen.getByTestId("conv-list")).getAllByRole("button").map((b) => b.textContent!.match(/(Active|Ended) [ABC]/)![0])).toEqual(["Active A", "Ended B", "Ended C"]);
  });

  it("only ended chats: says no active chats, and offers the toggle", async () => {
    signInAs("front_desk");
    mockApi({ "GET /api/frontdesk/conversations": [row("Ended B", { ended: true, ended_reason: "idle" })] });
    renderApp("/staff/frontdesk/conversations");
    expect(await screen.findByText(en["fd.chat.noneActive"])).toBeTruthy();
    expect(screen.getByTestId("conv-show-ended")).toBeTruthy();
  });
});

describe("key-only interruption on /call", () => {
  const evs = () => ({ onStatus: vi.fn(), onSpeaking: vi.fn(), onEmergency: vi.fn(), onAiUnavailable: vi.fn() });

  it("the client sends barge_mode, and nothing while there is no connection", () => {
    const s = new CallSession(evs());
    s.setSpeechBarge(true);
    const send = vi.fn();
    Object.assign(s, { ws: { send, readyState: WebSocket.OPEN } });
    s.setSpeechBarge(false);
    expect(send.mock.calls.map((c) => JSON.parse(c[0]))).toEqual([{ type: "barge_mode", speech: false }]);
  });

  it("speaking interruption is off by default; the hint shows while the assistant speaks, not in the introduction or an emergency", async () => {
    let ev!: ReturnType<typeof evs>;
    vi.spyOn(CallSession.prototype, "start").mockImplementation(async function (this: CallSession) {
      ev = (this as unknown as { ev: ReturnType<typeof evs> }).ev;
      ev.onStatus("consent");
      ev.onSpeaking(true);
    });
    vi.spyOn(CallSession.prototype, "hangup").mockImplementation(() => undefined);
    const barge = vi.spyOn(CallSession.prototype, "setSpeechBarge").mockImplementation(() => undefined);
    mockApi({ ...PUBLIC_ROUTES });
    renderApp("/call");
    const box = (await screen.findByTestId("call-barge-toggle")) as HTMLInputElement;
    expect(box.checked).toBe(false);
    await userEvent.click(screen.getByTestId("call-start"));
    expect(barge).not.toHaveBeenCalled();
    expect(screen.queryByTestId("call-interrupt-hint")).toBeNull(); // the introduction
    await waitFor(() => { ev.onStatus("active"); expect(screen.getByTestId("call-interrupt-hint").textContent).toBe("Press any key to interrupt"); });
    fireEvent.click(box);
    expect(barge).toHaveBeenCalledWith(true);
    await waitFor(() => { ev.onEmergency(); expect(screen.queryByTestId("call-interrupt-hint")).toBeNull(); });
  });
});

describe("chat: 'Did you mean the doctor shown below?'", () => {
  it("shows the doctor from the server and sends 1 or 2", async () => {
    const m = (id: number, role: string, text: string) => ({ id, role, text, template_key: null, created_at: "2031-01-01T09:00:00Z", author: null });
    const view = { id: "c1", mode: "ai", verified: false, language: "en", messages: [m(1, "assistant", "Hello, automated assistant.")] };
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/chat/status": { assistant: "available" },
      "POST /api/chat/conversations": { token: "tok", ...view },
      "POST /api/chat/conversations/current/messages": { ...view, new_messages: [], action: "clarify_doctor", ui: { kind: "doctor_confirm", doctor: "Dr Synthetic Akhtar", options: ["1", "2"] } },
    });
    renderApp("/book/chat");
    await screen.findByText(/automated assistant/);
    await userEvent.type(screen.getByLabelText("Your message"), "dr akter");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    const card = await screen.findByTestId("chat-doctor-confirm");
    expect(within(card).getByRole("heading").textContent).toBe("Dr Synthetic Akhtar");
    await userEvent.click(within(card).getByRole("button", { name: "Yes, this doctor" }));
    await waitFor(() => expect(calls.filter((c) => c.path.endsWith("/current/messages")).at(-1)!.body).toEqual({ text: "1" }));
  });
});
