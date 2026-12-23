import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PUBLIC_ROUTES, mockApi } from "./apiMock";
import { renderApp } from "./helpers";
import { CHAT_TOKEN_KEY } from "../src/patient/ChatPanel";
import { PATIENT_TOKEN_KEY } from "../src/patient/PatientSession";

// A-10 (owner 2026-12-23): the patient can end the chat (confirmed once) and start a new one (a
// NEW conversation). The verified web session is untouched. Synthetic data only.
afterEach(() => vi.unstubAllGlobals());
beforeEach(() => window.sessionStorage.clear());

const msg = (id: number, text: string) => ({ id, role: "assistant", text, template_key: "chat.welcome", created_at: "2031-01-01T09:00:00Z", author: null });
const view = (id: string, extra: object = {}) => ({ id, mode: "ai", verified: false, language: "en", messages: [msg(1, `Hello from ${id}`)], ...extra });

describe("A-10: end chat / start a new chat", () => {
  it("ends the chat after one confirmation, then starts a new conversation; the patient session stays", async () => {
    window.sessionStorage.setItem(PATIENT_TOKEN_KEY, "pt-keep");
    let n = 0;
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/chat/status": { assistant: "available" },
      "POST /api/chat/conversations": () => {
        n += 1;
        return { token: `chat-tok-${n}`, ...view(`c${n}`) };
      },
      "POST /api/chat/conversations/current/end": (req) => view("c1", { ended_by_patient: req.headers.get("X-Chat-Token") === "chat-tok-1" }),
    });
    renderApp("/book/chat");
    expect(await screen.findByText("Hello from c1")).toBeTruthy();
    await userEvent.click(screen.getByTestId("chat-end"));
    // asked once; "Keep chatting" would cancel
    expect(screen.getByTestId("chat-end-confirm")).toBeTruthy();
    expect(calls.some((c) => c.path === "/api/chat/conversations/current/end")).toBe(false);
    await userEvent.click(screen.getByTestId("chat-end-yes"));
    expect(await screen.findByTestId("chat-ended")).toBeTruthy();
    const ended = calls.find((c) => c.path === "/api/chat/conversations/current/end")!;
    expect(ended.headers.get("X-Chat-Token")).toBe("chat-tok-1");
    expect(screen.queryByLabelText("Your message")).toBeNull(); // nothing more to type here
    await userEvent.click(screen.getByTestId("chat-new"));
    expect(await screen.findByText("Hello from c2")).toBeTruthy();
    expect(window.sessionStorage.getItem(CHAT_TOKEN_KEY)).toBe("chat-tok-2");
    expect(window.sessionStorage.getItem(PATIENT_TOKEN_KEY)).toBe("pt-keep");
    expect(screen.queryByTestId("chat-ended")).toBeNull();
    expect(screen.getByLabelText("Your message")).toBeTruthy();
  });

  it("an ended chat reopened in the same tab shows the ended panel and the new-chat button", async () => {
    window.sessionStorage.setItem(CHAT_TOKEN_KEY, "chat-old");
    mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/chat/status": { assistant: "available" },
      "GET /api/chat/conversations/current": view("old", { ended_by_patient: true }),
    });
    renderApp("/book/chat");
    expect(await screen.findByTestId("chat-ended")).toBeTruthy();
    expect(screen.getByTestId("chat-new")).toBeTruthy();
  });

  it("keep chatting cancels without ending", async () => {
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/chat/status": { assistant: "available" },
      "POST /api/chat/conversations": { token: "chat-tok-1", ...view("c1") },
    });
    renderApp("/book/chat");
    await screen.findByText("Hello from c1");
    await userEvent.click(screen.getByTestId("chat-end"));
    await userEvent.click(screen.getByRole("button", { name: "Keep chatting" }));
    await waitFor(() => expect(screen.getByTestId("chat-end")).toBeTruthy());
    expect(calls.some((c) => c.path === "/api/chat/conversations/current/end")).toBe(false);
  });
});
