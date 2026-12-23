import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PUBLIC_ROUTES, json, mockApi, type Handler } from "./apiMock";
import { renderApp, signInAs } from "./helpers";
import { PATIENT_TOKEN_KEY } from "../src/patient/PatientSession";

// Synthetic data only. The server is the authority for the draft -> approved state machine of an
// after-visit summary (ADR 0007, ADR 0034; rule 3): approval per language, checks re-run on every
// edit. The page must never offer Approve for a blocked, unchecked or unsaved text.
afterEach(() => vi.unstubAllGlobals());
beforeEach(() => window.sessionStorage.clear());

const PASS = { result: "pass", reason_code: null, codes: [], block_kind: null };
const BLOCK = { result: "block", reason_code: "content.dose", codes: ["content.dose", "guard.not_safe"], block_kind: "clinical" };

function text(id: string, language: "en" | "ur", body: string, check: object = PASS, extra: object = {}) {
  return {
    id,
    language,
    body,
    draft_body: body,
    edited: false,
    state: "draft",
    check,
    approved_by_name: null,
    approved_at: null,
    rejection_reason: null,
    ...extra,
  };
}

const ITEM = {
  kind: "after_visit_summary",
  summary_id: "s1",
  encounter_id: "e1",
  patient_id: "p1",
  patient_name: "Synthetic Patient",
  mrn: "MRN-SYN-1",
  preferred_language: "ur",
  visit_date: "2031-01-02",
  clinician_name: "Dr Synthetic Ahmed",
  created_at: "2031-01-02T10:00:00Z",
  model_id: "synthetic-30b",
  prompt_version: "avs.v1",
  dropped_steps: 1,
  source_note: { note_version_id: "nv1", body: "Synthetic approved note.\nPlan: blood count test." },
  facts: { tests: ["Full blood count"], referrals: [], follow_ups: [], next_appointment: null },
  texts: [text("tx-ur", "ur", "مصنوعی خلاصہ"), text("tx-en", "en", "Synthetic summary: a blood test was arranged.")],
};

const CAND = {
  encounter_id: "e2",
  patient_id: "p2",
  patient_name: "Synthetic Other",
  mrn: "MRN-SYN-2",
  visit_date: "2031-01-03",
  clinician_name: "Dr Synthetic Ahmed",
  note_version_id: "nv2",
};

const routes = (over: Record<string, Handler | object> = {}) => ({
  "GET /api/reviews/visit-summaries/candidates": [CAND],
  "GET /api/reviews/queue": { items: [ITEM] },
  ...over,
});

describe("clinician review queue", () => {
  it("shows the source note beside both languages, English first, Urdu right-to-left", async () => {
    signInAs("clinician");
    mockApi(routes());
    renderApp("/staff/clinician/reviews");
    const card = await screen.findByTestId("review-item");
    expect(within(card).getByTestId("review-source").textContent).toContain("Plan: blood count test.");
    expect(within(card).getByText(/synthetic-30b/)).toBeTruthy();
    expect(within(card).getByTestId("review-dropped").textContent).toBe("1 AI step(s) removed: no source in the note");
    const panels = within(card).getAllByTestId(/^review-lang-/);
    expect(panels.map((p) => p.dataset.testid)).toEqual(["review-lang-en", "review-lang-ur"]);
    const ur = within(panels[1]).getByLabelText("Urdu summary text");
    expect(ur.getAttribute("dir")).toBe("rtl");
    expect(ur.getAttribute("lang")).toBe("ur");
    expect(within(panels[0]).getByText("Checks passed")).toBeTruthy();
    expect((within(panels[0]).getByRole("button", { name: "Approve English" }) as HTMLButtonElement).disabled).toBe(false);
    expect(screen.getByTestId("review-candidate").textContent).toContain("Synthetic Other");
  });

  it("a blocked check disables Approve and explains why, with the reason codes", async () => {
    signInAs("clinician");
    mockApi(routes({ "GET /api/reviews/queue": { items: [{ ...ITEM, texts: [text("tx-en", "en", "Take 500 mg twice a day.", BLOCK)] }] } }));
    renderApp("/staff/clinician/reviews");
    const panel = await screen.findByTestId("review-lang-en");
    expect((within(panel).getByRole("button", { name: "Approve English" }) as HTMLButtonElement).disabled).toBe(true);
    expect(within(panel).getByText(/contains clinical content/)).toBeTruthy();
    expect(within(panel).getByTestId("review-codes").textContent).toContain("content.dose, guard.not_safe");
  });

  it("an edit is saved with PUT and the re-checked result is shown; unsaved edits block approval", async () => {
    signInAs("clinician");
    const edited = "Synthetic summary: take 2 tablets.";
    const { calls } = mockApi(
      routes({
        "PUT /api/reviews/visit-summaries/texts/tx-en": (req) => ({
          ...ITEM,
          texts: [text("tx-en", "en", (req.body as { body: string }).body, BLOCK, { edited: true }), ITEM.texts[0]],
        }),
      }),
    );
    renderApp("/staff/clinician/reviews");
    const panel = await screen.findByTestId("review-lang-en");
    const box = within(panel).getByLabelText("English summary text");
    await userEvent.clear(box);
    await userEvent.type(box, edited);
    expect((within(panel).getByRole("button", { name: "Approve English" }) as HTMLButtonElement).disabled).toBe(true);
    await userEvent.click(within(panel).getByRole("button", { name: "Save edit to English" }));
    const put = calls.find((c) => c.method === "PUT")!;
    expect(put.path).toBe("/api/reviews/visit-summaries/texts/tx-en");
    expect(put.body).toEqual({ body: edited });
    const again = await screen.findByTestId("review-lang-en");
    expect(await within(again).findByText(/contains clinical content/)).toBeTruthy();
    expect((within(again).getByRole("button", { name: "Approve English" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("approve calls the per-language URL and shows delivery and SMS status", async () => {
    signInAs("clinician");
    const approvedItem = {
      ...ITEM,
      texts: [text("tx-en", "en", ITEM.texts[1].body, PASS, { state: "approved", approved_by_name: "Dr Synthetic Ahmed", approved_at: "2031-01-02T11:00:00Z" }), ITEM.texts[0]],
    };
    const { calls } = mockApi(
      routes({
        "POST /api/reviews/visit-summaries/texts/tx-en/approve": { item: approvedItem, delivered: true, sms: { sent: false, reason_code: "sms.no_phone" } },
      }),
    );
    renderApp("/staff/clinician/reviews");
    const panel = await screen.findByTestId("review-lang-en");
    await userEvent.click(within(panel).getByRole("button", { name: "Approve English" }));
    expect(calls.find((c) => c.method === "POST")!.path).toBe("/api/reviews/visit-summaries/texts/tx-en/approve");
    const result = await screen.findByTestId("review-approve-result");
    expect(result.textContent).toContain("Approved and shown to the patient");
    expect(result.textContent).toContain("SMS not sent: sms.no_phone");
    const after = screen.getByTestId("review-lang-en");
    expect(within(after).getByTestId("review-approved-by").textContent).toContain("Dr Synthetic Ahmed");
    expect(within(after).queryByRole("button", { name: "Approve English" })).toBeNull();
    // Urdu is still a separate draft decision.
    expect(within(screen.getByTestId("review-lang-ur")).getByRole("button", { name: "Approve Urdu" })).toBeTruthy();
  });

  it("a server refusal (check_blocked) on approve is shown", async () => {
    signInAs("clinician");
    mockApi(
      routes({
        "POST /api/reviews/visit-summaries/texts/tx-en/approve": () =>
          json({ detail: { code: "check_blocked", reason_code: "avs.safety_net_not_approved", block_kind: null } }, 409),
      }),
    );
    renderApp("/staff/clinician/reviews");
    const panel = await screen.findByTestId("review-lang-en");
    await userEvent.click(within(panel).getByRole("button", { name: "Approve English" }));
    expect(await within(panel).findByText(/safety-net line template is not approved/)).toBeTruthy();
  });

  it("reject needs a reason of at least 3 characters", async () => {
    signInAs("clinician");
    const { calls } = mockApi(
      routes({
        "POST /api/reviews/visit-summaries/texts/tx-ur/reject": (req) => ({
          ...ITEM,
          texts: [ITEM.texts[1], text("tx-ur", "ur", ITEM.texts[0].body, PASS, { state: "rejected", rejection_reason: (req.body as { reason: string }).reason })],
        }),
      }),
    );
    renderApp("/staff/clinician/reviews");
    const panel = await screen.findByTestId("review-lang-ur");
    await userEvent.click(within(panel).getByRole("button", { name: "Reject Urdu" }));
    await userEvent.type(within(panel).getByLabelText("Reason for rejecting Urdu"), "no");
    await userEvent.click(within(panel).getByRole("button", { name: "Confirm reject Urdu" }));
    expect(within(panel).getByText("Give a reason of at least 3 characters.")).toBeTruthy();
    expect(calls.some((c) => c.path.endsWith("/reject"))).toBe(false);
    await userEvent.type(within(panel).getByLabelText("Reason for rejecting Urdu"), "t wording");
    await userEvent.click(within(panel).getByRole("button", { name: "Confirm reject Urdu" }));
    const post = calls.find((c) => c.path.endsWith("/reject"))!;
    expect(post.path).toBe("/api/reviews/visit-summaries/texts/tx-ur/reject");
    expect(post.body).toEqual({ reason: "not wording" });
    await waitFor(() => expect(screen.getByTestId("review-lang-ur").textContent).toContain("not wording"));
  });

  it("Draft summary posts the encounter; an unavailable drafting service is explained", async () => {
    signInAs("clinician");
    const { calls } = mockApi(
      routes({
        "GET /api/reviews/queue": { items: [] },
        "POST /api/reviews/visit-summaries": () => json({ detail: "drafting_unavailable" }, 503),
      }),
    );
    renderApp("/staff/clinician/reviews");
    expect(await screen.findByText("No AI drafts are waiting for approval.")).toBeTruthy();
    const row = await screen.findByTestId("review-candidate");
    await userEvent.click(within(row).getByRole("button", { name: "Draft summary for Synthetic Other" }));
    const post = calls.find((c) => c.method === "POST")!;
    expect(post.path).toBe("/api/reviews/visit-summaries");
    expect(post.body).toEqual({ encounter_id: "e2" });
    expect(await within(row).findByText("The AI drafting service is unavailable. Try again later.")).toBeTruthy();
  });

  it("a successful draft moves the visit into the approval list", async () => {
    signInAs("clinician");
    mockApi(
      routes({
        "GET /api/reviews/queue": { items: [] },
        "POST /api/reviews/visit-summaries": { ...ITEM, summary_id: "s2", encounter_id: "e2", patient_name: "Synthetic Other" },
      }),
    );
    renderApp("/staff/clinician/reviews");
    const row = await screen.findByTestId("review-candidate");
    await userEvent.click(within(row).getByRole("button", { name: "Draft summary for Synthetic Other" }));
    const card = await screen.findByTestId("review-item");
    expect(card.textContent).toContain("Synthetic Other");
    expect(screen.queryByTestId("review-candidate")).toBeNull();
    expect(screen.getByText("No visits are waiting for a summary.")).toBeTruthy();
  });
});

describe("patient visit summaries on /book (approved languages only)", () => {
  const SUMMARY = {
    id: "vs1",
    visit_date: "2031-01-02",
    clinician_name: "Dr Synthetic Ahmed",
    texts: { en: "Synthetic English summary.", ur: "مصنوعی اردو خلاصہ" },
    delivered_at: "2031-01-02T11:00:00Z",
  };

  it("shows the preferred language first with a toggle to the other", async () => {
    window.sessionStorage.setItem(PATIENT_TOKEN_KEY, "pt-1");
    const { calls } = mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/patient/appointments": [],
      "GET /api/patient/messages": [],
      "GET /api/patient/visit-summaries": { preferred_language: "ur", summaries: [SUMMARY] },
    });
    renderApp("/book/appointments");
    const s = await screen.findByTestId("visit-summary");
    const body = within(s).getByTestId("visit-summary-body");
    expect(body.textContent).toBe("مصنوعی اردو خلاصہ");
    expect(body.getAttribute("dir")).toBe("rtl");
    expect(body.getAttribute("lang")).toBe("ur");
    expect(s.textContent).toContain("Dr Synthetic Ahmed");
    await userEvent.click(within(s).getByRole("button", { name: "Show in English" }));
    expect(within(s).getByTestId("visit-summary-body").textContent).toBe("Synthetic English summary.");
    expect(within(s).getByRole("button", { name: "اردو میں دیکھیں" })).toBeTruthy();
    const call = calls.find((c) => c.path === "/api/patient/visit-summaries")!;
    expect(call.headers.get("X-Patient-Session")).toBe("pt-1");
  });

  it("only one approved language: no toggle", async () => {
    window.sessionStorage.setItem(PATIENT_TOKEN_KEY, "pt-1");
    mockApi({
      ...PUBLIC_ROUTES,
      "GET /api/patient/appointments": [],
      "GET /api/patient/messages": [],
      "GET /api/patient/visit-summaries": { preferred_language: "ur", summaries: [{ ...SUMMARY, texts: { en: "Synthetic English summary." } }] },
    });
    renderApp("/book/appointments");
    const s = await screen.findByTestId("visit-summary");
    expect(within(s).getByTestId("visit-summary-body").textContent).toBe("Synthetic English summary.");
    expect(within(s).queryByRole("button")).toBeNull();
  });

  it("shows nothing when the list is empty or the call fails", async () => {
    for (const handler of [{ preferred_language: "en", summaries: [] }, () => json({ detail: "boom" }, 500)]) {
      window.sessionStorage.setItem(PATIENT_TOKEN_KEY, "pt-1");
      const { calls } = mockApi({
        ...PUBLIC_ROUTES,
        "GET /api/patient/appointments": [],
        "GET /api/patient/messages": [],
        "GET /api/patient/visit-summaries": handler,
      });
      const view = renderApp("/book/appointments");
      await waitFor(() => expect(calls.some((c) => c.path === "/api/patient/visit-summaries")).toBe(true));
      await new Promise((r) => setTimeout(r, 20));
      expect(screen.getByRole("heading", { level: 1 })).toBeTruthy();
      expect(screen.queryByTestId("visit-summary")).toBeNull();
      expect(screen.queryByTestId("clinic-messages")).toBeNull();
      view.unmount();
    }
  });
});
