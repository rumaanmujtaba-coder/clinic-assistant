import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { PATIENT_TOKEN_KEY } from "../src/patient/PatientSession";
import { APPT, PUBLIC_ROUTES, SLOT, json, mockApi } from "./apiMock";
import { renderApp } from "./helpers";

afterEach(() => vi.unstubAllGlobals());

const SENT_TEXT = "If the details match our records, we sent a code to the registered phone.";

async function startVerification(user: ReturnType<typeof userEvent.setup>) {
  const box = await screen.findByTestId("verify-identity");
  await user.type(within(box).getByLabelText("Medical record number (MRN)", { exact: false }), "SYN-000101");
  await user.type(within(box).getByLabelText("Date of birth"), "1980-01-31");
  await user.click(within(box).getByRole("button", { name: "Send me a code" }));
  return box;
}

describe("degraded banner (GET /public/status)", () => {
  it("is shown with the clinic phone when the assistant is limited", async () => {
    mockApi({ ...PUBLIC_ROUTES, "GET /api/public/status": { assistant: "limited", clinic_phone: "+92 51 1234567" } });
    renderApp("/book");
    const banner = await screen.findByTestId("degraded-banner");
    expect(banner.textContent).toContain("The assistant is limited right now");
    expect(banner.textContent).toContain("Booking on this page still works.");
    expect(banner.textContent).toContain("+92 51 1234567");
  });

  it("is shown (without a number) when the status call fails", async () => {
    mockApi({ ...PUBLIC_ROUTES, "GET /api/public/status": () => json({}, 503) });
    renderApp("/book/waitlist");
    const banner = await screen.findByTestId("degraded-banner");
    expect(banner.textContent).toContain("Booking on this page still works.");
    expect(banner.textContent).toContain("Please call the clinic front desk.");
  });

  it("is not shown when the assistant is available; the AI disclosure is always shown", async () => {
    mockApi(PUBLIC_ROUTES);
    renderApp("/book");
    await screen.findAllByTestId("slot");
    expect(screen.queryByTestId("degraded-banner")).toBeNull();
    expect(screen.getByTestId("ai-disclosure")).toBeTruthy();
  });

  it("/patient/booking redirects to /book without any login", async () => {
    mockApi(PUBLIC_ROUTES);
    renderApp("/patient/booking");
    await waitFor(() => expect(screen.getByTestId("location").textContent).toBe("/book"));
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Book an appointment");
  });
});

describe("identity verification", () => {
  it("code sent → wrong code (failed) → new code on the same id → locked shows the clinic phone", async () => {
    const confirms = ["failed", "locked"];
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "POST /api/patient/verify/start": { verification_id: "v-1", status: "challenge_issued" },
      "POST /api/patient/verify/confirm": () => ({ status: confirms.shift() }),
    });
    renderApp("/book/appointments");
    const user = userEvent.setup();
    const box = await startVerification(user);
    expect((await within(box).findByText(SENT_TEXT)).textContent).toBe(SENT_TEXT);
    const start = calls.find((c) => c.path === "/api/patient/verify/start")!;
    expect(start.body).toEqual({ mrn: "SYN-000101", dob: "1980-01-31", language: "en" });

    await user.type(within(box).getByLabelText("One-time code", { exact: false }), "111111");
    await user.click(within(box).getByRole("button", { name: "Confirm code" }));
    expect(await within(box).findByText("That code is not right")).toBeTruthy();
    // The wrong code is invalid now: no code field, only "Send a new code" (same verification id).
    expect(within(box).queryByLabelText("One-time code", { exact: false })).toBeNull();
    await user.click(within(box).getByRole("button", { name: "Send a new code" }));
    const starts = calls.filter((c) => c.path === "/api/patient/verify/start");
    expect(starts).toHaveLength(2);
    expect(starts[1].body).toEqual({ mrn: "SYN-000101", dob: "1980-01-31", language: "en", verification_id: "v-1" });

    await user.type(await within(box).findByLabelText("One-time code", { exact: false }), "222222");
    await user.click(within(box).getByRole("button", { name: "Confirm code" }));
    expect(await within(box).findByText("Too many attempts")).toBeTruthy();
    expect(box.textContent).toContain("The front desk will help you.");
    expect(box.textContent).toContain("+92 51 0000000");
    expect(window.sessionStorage.getItem(PATIENT_TOKEN_KEY)).toBeNull();
  });

  it("locked at start shows the locked message", async () => {
    mockApi({ ...PUBLIC_ROUTES, "POST /api/patient/verify/start": { verification_id: "v-2", status: "locked" } });
    renderApp("/book/appointments");
    const box = await startVerification(userEvent.setup());
    expect(await within(box).findByText("Too many attempts")).toBeTruthy();
  });

  it("expired code asks to start again", async () => {
    mockApi({
      ...PUBLIC_ROUTES,
      "POST /api/patient/verify/start": { verification_id: "v-3", status: "challenge_issued" },
      "POST /api/patient/verify/confirm": { status: "expired" },
    });
    renderApp("/book/appointments");
    const user = userEvent.setup();
    const box = await startVerification(user);
    await user.type(await within(box).findByLabelText("One-time code", { exact: false }), "123456");
    await user.click(within(box).getByRole("button", { name: "Confirm code" }));
    expect(await within(box).findByText("The code has expired")).toBeTruthy();
    expect(within(box).getByRole("button", { name: "Send me a code" })).toBeTruthy();
  });

  it("verified: token goes to sessionStorage only and is sent as X-Patient-Session", async () => {
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "POST /api/patient/verify/start": { verification_id: "v-4", status: "challenge_issued" },
      "POST /api/patient/verify/confirm": { status: "verified", session_token: "pt-secret", expires_at: "2031-01-01T00:00:00Z" },
      "GET /api/patient/appointments": [APPT],
    });
    renderApp("/book/appointments");
    const user = userEvent.setup();
    const box = await startVerification(user);
    await user.type(await within(box).findByLabelText("One-time code", { exact: false }), "123456");
    await user.click(within(box).getByRole("button", { name: "Confirm code" }));
    expect(await screen.findByTestId("appointment")).toBeTruthy();
    expect(window.sessionStorage.getItem(PATIENT_TOKEN_KEY)).toBe("pt-secret");
    expect(JSON.stringify({ ...window.localStorage })).not.toContain("pt-secret");
    const list = calls.find((c) => c.path === "/api/patient/appointments")!;
    expect(list.headers.get("X-Patient-Session")).toBe("pt-secret");
    expect(calls.every((c) => !c.path.includes("pt-secret") && !c.query.toString().includes("pt-secret"))).toBe(true);
  });
});

describe("my appointments: administrative fields only (H12-C3, ADR 0022)", () => {
  it("shows provider, time and location, never specialty; shows clinic messages", async () => {
    window.sessionStorage.setItem(PATIENT_TOKEN_KEY, "pt-1");
    mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/patient/appointments": [APPT],
      "GET /api/patient/messages": [{ id: "sm1", body: "Please bring your old reports.", created_at: "2031-01-01T08:00:00Z" }],
    });
    renderApp("/book/appointments");
    const card = await screen.findByTestId("appointment");
    expect(card.textContent).toContain("Synthetic Clinic");
    expect(card.textContent).toContain(APPT.provider_name);
    expect(card.textContent).not.toMatch(/general|practice/i);
    const msgs = await screen.findByTestId("clinic-messages");
    expect(msgs.textContent).toContain("Please bring your old reports.");
  });
});

describe("booking", () => {
  it("shows confirmation.text (approved template render) and the SMS note", async () => {
    window.sessionStorage.setItem(PATIENT_TOKEN_KEY, "pt-1");
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "POST /api/patient/appointments": { appointment: APPT, confirmation: { sent: true, text: "Your appointment is confirmed (template).", sms_sent: true } },
    });
    renderApp("/book");
    const user = userEvent.setup();
    await user.click((await screen.findAllByRole("button", { name: /^Book .* with Dr Synthetic Ahmed$/ }))[0]);
    await user.click(await screen.findByRole("button", { name: "Confirm booking" }));
    const result = await screen.findByTestId("booking-result");
    expect(within(result).getByTestId("confirmation-text").textContent).toBe("Your appointment is confirmed (template).");
    expect(within(result).getByTestId("confirmation-text").getAttribute("dir")).toBe("auto");
    expect(result.textContent).toContain("A confirmation SMS was sent");
    expect(calls.filter((c) => c.method === "POST" && c.path === "/api/patient/appointments").map((c) => c.body)).toEqual([{ slot_id: SLOT.id }]);
  });

  it("falls back to our own text when the gate blocked the confirmation", async () => {
    window.sessionStorage.setItem(PATIENT_TOKEN_KEY, "pt-1");
    mockApi({ ...PUBLIC_ROUTES, "POST /api/patient/appointments": { appointment: APPT, confirmation: { sent: false, text: null, sms_sent: false } } });
    renderApp("/book");
    const user = userEvent.setup();
    await user.click((await screen.findAllByRole("button", { name: /^Book / }))[0]);
    await user.click(await screen.findByRole("button", { name: "Confirm booking" }));
    const result = await screen.findByTestId("booking-result");
    expect(result.textContent).toContain("Your appointment is booked for");
    expect(result.textContent).not.toContain("SMS");
  });

  it("asks for verification before booking when there is no session", async () => {
    mockApi(PUBLIC_ROUTES);
    renderApp("/book");
    const user = userEvent.setup();
    await user.click((await screen.findAllByRole("button", { name: /^Book / }))[0]);
    expect(await screen.findByTestId("verify-identity")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Confirm booking" })).toBeNull();
  });

  it("409 slot_taken shows clear text", async () => {
    window.sessionStorage.setItem(PATIENT_TOKEN_KEY, "pt-1");
    mockApi({ ...PUBLIC_ROUTES, "POST /api/patient/appointments": () => json({ detail: "slot_taken" }, 409) });
    renderApp("/book");
    const user = userEvent.setup();
    await user.click((await screen.findAllByRole("button", { name: /^Book / }))[0]);
    await user.click(await screen.findByRole("button", { name: "Confirm booking" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Someone else has just booked that time.");
  });

  it("cancel needs a second click, then shows the cancelled result", async () => {
    window.sessionStorage.setItem(PATIENT_TOKEN_KEY, "pt-1");
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/patient/appointments": [APPT],
      "POST /api/patient/appointments/appt-1/cancel": { appointment: { ...APPT, status: "cancelled" }, confirmation: { sent: false, text: null, sms_sent: true } },
    });
    renderApp("/book/appointments");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Cancel appointment" }));
    expect(calls.some((c) => c.path.endsWith("/cancel"))).toBe(false);
    await user.click(screen.getByRole("button", { name: "Yes, cancel it" }));
    const result = await screen.findByTestId("booking-result");
    expect(result.textContent).toContain("Appointment cancelled");
    expect(result.textContent).toContain("A confirmation SMS was sent");
  });
});

describe("waitlist offers", () => {
  const entry = {
    id: "wl-1",
    specialty: "general_practice",
    provider_id: null,
    provider_name: null,
    earliest: "2031-03-01",
    latest: "2031-03-20",
    status: "offered",
    created_at: "2031-02-01T00:00:00Z",
    offer: { id: "off-1", slot_id: SLOT.id, starts_at: SLOT.starts_at, provider_name: SLOT.provider_name, expires_at: "2031-03-09T12:00:00Z" },
  };

  it("shows the offer with Accept / Decline; Accept books", async () => {
    window.sessionStorage.setItem(PATIENT_TOKEN_KEY, "pt-1");
    mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/patient/waitlist": [entry],
      "POST /api/patient/waitlist/offers/off-1/accept": { appointment: APPT, confirmation: { sent: true, text: "Confirmed (template).", sms_sent: false } },
    });
    renderApp("/book/waitlist");
    const offer = await screen.findByTestId("offer");
    expect(offer.textContent).toContain(SLOT.provider_name);
    expect(within(offer).getByRole("button", { name: "Decline" })).toBeTruthy();
    await userEvent.setup().click(within(offer).getByRole("button", { name: "Accept this time" }));
    expect((await screen.findByTestId("booking-result")).textContent).toContain("Confirmed (template).");
  });

  it("409 offer_not_live shows clear text", async () => {
    window.sessionStorage.setItem(PATIENT_TOKEN_KEY, "pt-1");
    mockApi({ ...PUBLIC_ROUTES, "GET /api/patient/waitlist": [entry], "POST /api/patient/waitlist/offers/off-1/accept": () => json({ detail: "offer_not_live" }, 409) });
    renderApp("/book/waitlist");
    await userEvent.setup().click(within(await screen.findByTestId("offer")).getByRole("button", { name: "Accept this time" }));
    expect((await screen.findByRole("alert")).textContent).toContain("This offer is no longer available.");
  });

  it("an expired session (401) asks the patient to verify again", async () => {
    window.sessionStorage.setItem(PATIENT_TOKEN_KEY, "pt-old");
    mockApi({ ...PUBLIC_ROUTES, "GET /api/patient/waitlist": () => json({ detail: "verification_required" }, 401) });
    renderApp("/book/waitlist");
    expect(await screen.findByTestId("verify-identity")).toBeTruthy();
    expect(window.sessionStorage.getItem(PATIENT_TOKEN_KEY)).toBeNull();
  });
});
