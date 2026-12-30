import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CallSession, type CallEvents } from "../src/patient/call/callClient";
import { PUBLIC_ROUTES, mockApi } from "./apiMock";
import { renderApp } from "./helpers";

// ADR 0041: the short opening on screen, and "Show what the assistant heard". Synthetic data only.
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function startCall() {
  let session!: CallSession;
  let ev!: CallEvents;
  vi.spyOn(CallSession.prototype, "start").mockImplementation(async function (this: CallSession) {
    session = this;
    ev = (this as unknown as { ev: CallEvents }).ev;
    ev.onStatus("consent");
    ev.onSpeaking(true);
  });
  vi.spyOn(CallSession.prototype, "hangup").mockImplementation(() => undefined);
  mockApi({ ...PUBLIC_ROUTES });
  renderApp("/call");
  await userEvent.click(await screen.findByTestId("call-start"));
  return { ev, send: (m: object) => session.onMessage(JSON.stringify(m)) };
}

describe("ADR 0041: /call", () => {
  it("the full disclosure is on screen; the key hint appears after the first sentence", async () => {
    const { send } = await startCall();
    const full = screen.getByTestId("call-disclosure-full").textContent ?? "";
    for (const part of ["not a doctor", "cannot give medical advice", "transcribed", "records"]) expect(full).toContain(part);
    send({ type: "speaking", template_key: "voice.disclosure_intro" });
    expect(screen.queryByTestId("call-interrupt-hint")).toBeNull();
    send({ type: "speaking", template_key: "voice.consent_question" });
    await waitFor(() => expect(screen.getByTestId("call-interrupt-hint")).toBeTruthy());
  });

  it("shows each turn, whether it was unclear and what was understood; can be hidden", async () => {
    const { send } = await startCall();
    expect(screen.queryByTestId("call-heard-list")).toBeNull(); // the server did not offer it
    send({ type: "heard_available" });
    send({ type: "heard", n: 1, text: "froiday", unclear: ["low_confidence"] });
    send({ type: "heard", n: 2, text: "skin doctor", unclear: [] });
    send({ type: "heard", n: 2, understood: { intent: "book_appointment", specialty: "dermatology" } });
    const list = await screen.findByTestId("call-heard-list");
    await waitFor(() => expect(list.querySelectorAll("li")).toHaveLength(2));
    // newest first; plain words, used / ignored in words, the raw code kept in a tooltip
    const [newest, oldest] = [...list.querySelectorAll("li")];
    await waitFor(() => expect(newest.textContent).toContain("Used"));
    expect(newest.textContent).toContain("Book an appointment");
    expect(newest.textContent).toContain("Dermatology (skin)");
    expect(oldest.textContent).toContain("froiday");
    expect(oldest.textContent).toContain("Ignored");
    expect(oldest.textContent).toContain("Not clear enough");
    expect(oldest.querySelector('[role="tooltip"]')?.textContent).toBe("low_confidence");
    expect(list.textContent).toContain("intent=book_appointment, specialty=dermatology");
    const box = screen.getByTestId("call-heard-toggle") as HTMLInputElement;
    expect(box.checked).toBe(true);
    await userEvent.click(box);
    expect(screen.queryByTestId("call-heard-list")).toBeNull();
  });
});
