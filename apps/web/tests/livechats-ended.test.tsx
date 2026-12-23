import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import en from "../src/i18n/en.json";
import { json, mockApi } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

// Owner items A-3 / A-5 (manual testing 2026-12-23). Synthetic data only.
// A minimal Service health body (shape of GET /admin/health).
const HEALTH = {
  generated_at: "2031-03-12T05:00:00+00:00",
  services: [{ name: "clinic-backend", status: "up", detail: "serving_this_page" }],
  host_containers: null,
  endpoints: [],
  limiter: [],
  memory: { status: "ok", envelope_gib: 28, headroom_gib: 6, alert_mem_available_gib: 8, lines: [], resident_footprint_gib: null, footprints_from: null, host: null, swap_growth_15min_gib: null },
  audit_chain: { state: "missing", generated_at: null, age_s: null, refresh_command: "uv run python -m scripts.admin.snapshot", result: null },
  residual_risks: [],
};
const ROW = { created_at: "2031-01-01T09:00:00Z", patient_id: null, patient_name: null, mrn: null, last_activity: "2031-01-01T09:00:00Z", urgency: "none", escalated: false, needs_staff: false };
const view = (over: object) => ({ id: "c1", mode: "ai", channel: "voice", language: "en", patient: null, escalations: [], messages: [], ended: false, ended_reason: null, in_callback_queue: false, ...over });

describe("live chats: ended calls and idle chats (A-3)", () => {
  it("shows Ended instead of 'Assistant answering', disables take-over, offers call / callback", async () => {
    signInAs("front_desk");
    let queued = false;
    const ended = () => view({ ended: true, ended_reason: "call_ended", in_callback_queue: queued, patient: { id: "p1", name: "Synthetic Caller", mrn: "SYN-000301", phone: "+920012345678" } });
    const { calls } = mockApi({
      "GET /api/frontdesk/conversations": [{ ...ROW, id: "c1", mode: "ai", channel: "voice", ended: true, ended_reason: "call_ended" }],
      "GET /api/frontdesk/conversations/c1": () => ended(),
      "POST /api/frontdesk/conversations/c1/callback": () => {
        queued = true;
        return { ...ended(), status: "queued" };
      },
    });
    renderApp("/staff/frontdesk/conversations?c=c1");
    const panel = await screen.findByTestId("conv-ended-panel");
    expect(screen.getByTestId("conv-mode").textContent).toBe(en["fd.chat.ended"]);
    expect(within(screen.getByTestId("conv-list")).getByTestId("conv-ended").textContent).toBe(en["fd.chat.ended"]);
    expect(screen.queryByText(en["fd.chat.modeAi"])).toBeNull();
    expect(within(panel).getByText(en["fd.chat.endedCall"])).toBeTruthy();
    expect((screen.getByTestId("conv-takeover") as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByTestId("conv-call-patient").getAttribute("href")).toBe("tel:+920012345678");
    await userEvent.click(screen.getByTestId("conv-add-callback"));
    await waitFor(() => expect(screen.getByTestId("conv-callback-status").textContent).toBe(en["fd.chat.callbackQueued"]));
    expect(calls.some((c) => c.method === "POST" && c.path === "/api/frontdesk/conversations/c1/callback")).toBe(true);
    expect(calls.some((c) => c.path.endsWith("/takeover"))).toBe(false);
    await waitFor(() => expect((screen.getByTestId("conv-add-callback") as HTMLButtonElement).disabled).toBe(true));
  });

  it("an ended chat held by staff has no message box or quick replies; no phone -> says so", async () => {
    signInAs("front_desk");
    mockApi({
      "GET /api/frontdesk/conversations": [{ ...ROW, id: "c1", mode: "human", channel: "chat", ended: true, ended_reason: "idle" }],
      "GET /api/frontdesk/conversations/c1": view({ mode: "human", channel: "chat", ended: true, ended_reason: "idle" }),
    });
    renderApp("/staff/frontdesk/conversations?c=c1");
    const panel = await screen.findByTestId("conv-ended-panel");
    expect(within(panel).getByText(en["fd.chat.endedIdle"])).toBeTruthy();
    expect(screen.getByTestId("conv-no-phone").textContent).toBe(en["fd.chat.noPhone"]);
    expect(screen.queryByLabelText(en["fd.chat.message"])).toBeNull();
    expect(screen.queryByTestId("quick-replies")).toBeNull();
  });

  it("a live chat keeps take-over; a 409 conversation_ended on take-over shows the reason", async () => {
    signInAs("front_desk");
    let endedNow = false;
    mockApi({
      "GET /api/frontdesk/conversations": [{ ...ROW, id: "c1", mode: "ai", channel: "chat", ended: false }],
      "GET /api/frontdesk/conversations/c1": () => view({ channel: "chat", ended: endedNow, ended_reason: endedNow ? "idle" : null }),
      "POST /api/frontdesk/conversations/c1/takeover": () => {
        endedNow = true;
        return json({ detail: "conversation_ended" }, 409);
      },
    });
    renderApp("/staff/frontdesk/conversations?c=c1");
    const btn = (await screen.findByTestId("conv-takeover")) as HTMLButtonElement;
    expect(btn.disabled).toBe(false);
    expect(screen.queryByTestId("conv-ended-panel")).toBeNull();
    await userEvent.click(btn);
    expect(await screen.findByTestId("conv-ended-refused")).toBeTruthy();
    expect(screen.getByTestId("conv-ended-refused").textContent).toBe(en["fd.chat.endedRefused"]);
  });
});

describe("service health: clinic phone placeholder (A-5)", () => {
  it("warns while the clinic phone is the placeholder, and not otherwise", async () => {
    signInAs("admin");
    mockApi({ "GET /api/admin/health": { ...HEALTH, config_warnings: [{ code: "clinic_phone_placeholder", setting: "CLINIC_PHONE" }] } });
    const { unmount } = renderApp("/staff/admin/health");
    const w = await screen.findByTestId("h-config-clinic_phone_placeholder");
    expect(w.textContent).toContain("+920000000000");
    expect(w.textContent).toContain("CLINIC_PHONE");
    unmount();
    mockApi({ "GET /api/admin/health": { ...HEALTH, config_warnings: [] } });
    renderApp("/staff/admin/health");
    await screen.findByTestId("h-services");
    expect(screen.queryByTestId("h-config-clinic_phone_placeholder")).toBeNull();
  });
});
