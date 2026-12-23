import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PUBLIC_ROUTES, SLOT, json, mockApi } from "./apiMock";
import { renderApp, signInAs } from "./helpers";
import { CHAT_TOKEN_KEY } from "../src/patient/ChatPanel";
import { PATIENT_TOKEN_KEY } from "../src/patient/PatientSession";

// Synthetic data only. Assistant text is whatever the server sent (approved templates); the
// client never writes a reply itself.
afterEach(() => vi.unstubAllGlobals());
beforeEach(() => window.sessionStorage.clear());

const msg = (id: number, role: string, text: string, template_key: string | null = null, author: string | null = null) => ({
  id,
  role,
  text,
  template_key,
  created_at: "2031-01-01T09:00:00Z",
  author,
});
const WELCOME = msg(1, "assistant", "Hello, I am the clinic's automated assistant.", "chat.welcome");
const view = (messages: unknown[], mode = "ai") => ({ id: "c1", mode, verified: false, language: "en", messages });

describe("patient chat", () => {
  it("starts a conversation, sends messages with the chat token, offers slots and asks for verification", async () => {
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/chat/status": { assistant: "available" },
      "POST /api/chat/conversations": { token: "chat-tok-1", ...view([WELCOME]) },
      "POST /api/chat/conversations/current/messages": (req) => {
        const text = (req.body as { text: string }).text;
        const out = [WELCOME, msg(2, "patient", text), msg(3, "assistant", "Here are some times.", "chat.slots_offered")];
        return { ...view(out), new_messages: out.slice(1), action: "book_appointment", ui: { kind: "slots", slots: [{ slot_id: SLOT.id, provider_name: SLOT.provider_name, starts_at: SLOT.starts_at }] } };
      },
    });
    renderApp("/book/chat");
    expect(await screen.findByText(/automated assistant/)).toBeTruthy();
    expect(window.sessionStorage.getItem(CHAT_TOKEN_KEY)).toBe("chat-tok-1");
    expect(screen.getByRole("log")).toBeTruthy();
    expect(screen.getByTestId("ai-disclosure")).toBeTruthy();
    await userEvent.type(screen.getByLabelText("Your message"), "book me a GP visit");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(await screen.findByText("Here are some times.")).toBeTruthy();
    const sent = calls.find((c) => c.path === "/api/chat/conversations/current/messages")!;
    expect(sent.headers.get("X-Chat-Token")).toBe("chat-tok-1");
    expect(sent.path).not.toContain("chat-tok");
    const slots = screen.getByTestId("chat-slots");
    await userEvent.click(within(slots).getAllByRole("button")[0]);
    // no verified session yet: verify first, nothing booked
    expect(await screen.findByTestId("chat-verify")).toBeTruthy();
    expect(calls.some((c) => c.path === "/api/chat/conversations/current/book")).toBe(false);
  });

  it("E-z: after booking the same-day time, the nurse's intake questions show their option buttons", async () => {
    window.sessionStorage.setItem(PATIENT_TOKEN_KEY, "pt-urgent");
    const offer = msg(3, "assistant", "To book a same-day appointment, please verify your identity.", "chat.urgent_verify_for_same_day");
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/chat/status": { assistant: "available" },
      "POST /api/chat/conversations": { token: "chat-tok-u", ...view([WELCOME]) },
      "POST /api/chat/conversations/current/messages": () => ({
        ...view([WELCOME, msg(2, "patient", "Synthetic lump"), offer]),
        new_messages: [offer],
        action: "escalated_urgent",
        ui: { kind: "slots", slots: [{ slot_id: SLOT.id, provider_name: SLOT.provider_name, starts_at: SLOT.starts_at }] },
      }),
      "POST /api/chat/conversations/current/book": () => {
        const out = [WELCOME, offer, msg(4, "assistant", "Your appointment is booked.", "booking.appointment_confirmed"), msg(5, "assistant", "When did this start? Reply 1 for today …", "intake.onset")];
        return { ...view(out), verified: true, appointment_id: "a1", new_messages: out.slice(2), ui: { kind: "options", options: ["1", "2", "3", "4"] } };
      },
    });
    renderApp("/book/chat");
    await screen.findByText(/automated assistant/);
    await userEvent.type(screen.getByLabelText("Your message"), "Synthetic lump");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    await userEvent.click(within(await screen.findByTestId("chat-slots")).getAllByRole("button")[0]);
    const options = await screen.findByTestId("chat-options");
    expect(within(options).getAllByRole("button").map((b) => b.textContent)).toEqual(["1", "2", "3", "4"]);
    const book = calls.find((c) => c.path === "/api/chat/conversations/current/book")!;
    expect(book.headers.get("X-Patient-Session")).toBe("pt-urgent");
  });

  it("'Ask for staff' sends the staff word; the limited assistant shows the degraded notice", async () => {
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/chat/status": { assistant: "limited" },
      "POST /api/chat/conversations": { token: "chat-tok-2", ...view([WELCOME]) },
      "POST /api/chat/conversations/current/messages": () => ({ ...view([WELCOME]), new_messages: [], action: "request_human", ui: null }),
    });
    renderApp("/book/chat");
    expect(await screen.findByTestId("chat-degraded")).toBeTruthy();
    await screen.findByText(/automated assistant/);
    await userEvent.click(screen.getByRole("button", { name: "Ask for staff in this chat" }));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/chat/conversations/current/messages")).toBe(true));
    const sent = calls.find((c) => c.path === "/api/chat/conversations/current/messages")!;
    expect(sent.body).toEqual({ text: "staff" });
  });
});

describe("red-flag banner on the live queue (H17-C2)", () => {
  it("stays until an action is recorded; only the three actions exist", async () => {
    let acknowledged = false;
    const item = () => ({ id: "e1", kind: "escalation", urgency: "emergency", reason_codes: ["rf.chest_pain"], patient_id: null, patient_name: null, created_at: "2031-01-01T09:05:00Z", actions: acknowledged ? ["call_patient"] : [], acknowledged, conversation_id: null });
    signInAs("front_desk");
    const { calls } = mockApi({
      "GET /api/frontdesk/queue": () => [item()],
      "POST /api/frontdesk/escalations/e1/actions": () => {
        acknowledged = true;
        return { actions: ["call_patient"], acknowledged: true };
      },
    });
    renderApp("/staff/frontdesk/queue");
    const banner = await screen.findByTestId("redflag-banner");
    const buttons = within(banner).getAllByRole("button").map((b) => b.textContent);
    expect(buttons).toEqual(["Take over", "Assign to clinician", "Call patient"]);
    await userEvent.keyboard("{Escape}");
    expect(screen.getByTestId("redflag-banner")).toBeTruthy();
    await userEvent.click(within(banner).getByRole("button", { name: "Call patient" }));
    await waitFor(() => expect(screen.queryByTestId("redflag-banner")).toBeNull());
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.body).toEqual({ action: "call_patient" });
  });
});

describe("live chats console", () => {
  it("takes over, shows a blocked staff message with its reason, and hands back", async () => {
    let mode = "ai";
    const staffView = () => ({ id: "c1", mode, language: "en", patient: null, escalations: [], messages: [WELCOME] });
    signInAs("front_desk");
    mockApi({
      "GET /api/frontdesk/conversations": () => [{ id: "c1", created_at: "2031-01-01T09:00:00Z", mode, patient_id: null, patient_name: null, mrn: null, last_activity: "2031-01-01T09:00:00Z", urgency: "routine", escalated: false, needs_staff: true }],
      "GET /api/frontdesk/conversations/c1": () => staffView(),
      "POST /api/frontdesk/conversations/c1/takeover": () => {
        mode = "human";
        return staffView();
      },
      "POST /api/frontdesk/conversations/c1/handback": () => {
        mode = "ai";
        return staffView();
      },
      "POST /api/frontdesk/conversations/c1/messages": () => ({ ...staffView(), status: "blocked", reason_code: "content.result_disclosure", block_kind: "clinical", reason: "Clinical advice must come from a clinician." }),
    });
    renderApp("/staff/frontdesk/conversations");
    const list = await screen.findByTestId("conv-list");
    await userEvent.click(within(list).getByRole("button"));
    await userEvent.click(await screen.findByRole("button", { name: "Take over chat" }));
    expect((await screen.findByTestId("conv-mode")).textContent).toBe("Staff answering");
    await userEvent.type(screen.getByLabelText(/Your message/), "Your test is fine.");
    await userEvent.click(screen.getByRole("button", { name: "Send" }));
    expect((await screen.findByTestId("staff-blocked")).textContent).toContain("Clinical advice must come from a clinician");
    await userEvent.click(screen.getByRole("button", { name: "Hand back to the assistant" }));
    await waitFor(() => expect(screen.getByTestId("conv-mode").textContent).toBe("Assistant answering"));
  });
});

describe("waitlist", () => {
  it("lets a verified patient leave the waitlist", async () => {
    window.sessionStorage.setItem("clinic.patient.session.v1", "ptok");
    const entry = { id: "wl-1", specialty: "dermatology", provider_id: null, provider_name: null, earliest: "2031-03-01", latest: "2031-03-20", status: "waiting", created_at: "2031-02-01T00:00:00Z", offer: null };
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/patient/waitlist": [entry],
      "POST /api/patient/waitlist/wl-1/leave": () => json([{ ...entry, status: "cancelled" }]),
    });
    renderApp("/book/waitlist");
    await userEvent.click(await screen.findByRole("button", { name: "Leave the waitlist" }));
    expect(await screen.findByText("You have left the waitlist.")).toBeTruthy();
    expect(calls.find((c) => c.path === "/api/patient/waitlist/wl-1/leave")!.headers.get("X-Patient-Session")).toBe("ptok");
    expect(screen.queryByRole("button", { name: "Leave the waitlist" })).toBeNull();
  });
});
