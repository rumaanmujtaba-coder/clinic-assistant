import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { mockApi } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

// Synthetic data only. D-2 (draft again after a rejection, with what changed; an identical text
// needs an explicit confirmation) and D-3 (the review queue is for clinicians only) - ADR 0039.
afterEach(() => vi.unstubAllGlobals());
beforeEach(() => window.sessionStorage.clear());

const PASS = { result: "pass", reason_code: null, codes: [], block_kind: null };

function text(id: string, language: "en" | "ur", body: string, extra: object = {}) {
  return {
    id,
    language,
    body,
    draft_body: body,
    edited: false,
    state: "draft",
    check: PASS,
    approved_by_name: null,
    approved_at: null,
    rejection_reason: null,
    previous_rejected: null,
    ...extra,
  };
}

const BASE = {
  kind: "after_visit_summary",
  summary_id: "s2",
  encounter_id: "e1",
  patient_id: "p1",
  patient_name: "Synthetic Patient",
  mrn: "MRN-SYN-1",
  preferred_language: "en",
  visit_date: "2031-01-02",
  clinician_name: "Dr Synthetic Ahmed",
  created_at: "2031-01-02T10:00:00Z",
  model_id: "synthetic-30b",
  prompt_version: "avs-next-steps-v1",
  dropped_steps: 0,
  source_note: { note_version_id: "nv1", body: "Synthetic approved note." },
  facts: { tests: ["Synthetic panel"], test_labels: { en: ["a blood test"], ur: ["خون کا ٹیسٹ"] }, referrals: [], follow_ups: [], next_appointment: null },
};

const CHANGED = {
  id: "old-en",
  body: "- Tests ordered: Synthetic panel",
  rejection_reason: "names a condition",
  rejected_at: "2031-01-02T10:30:00Z",
  identical: false,
  changes: [
    { op: "-", line: "- Tests ordered: Synthetic panel" },
    { op: "+", line: "- Tests ordered: a blood test" },
  ],
};

describe("D-2 draft again after a rejection", () => {
  it("a rejected visit is offered as Draft again, and the new draft shows what changed", async () => {
    signInAs("clinician");
    const { calls } = mockApi({
      "GET /api/reviews/visit-summaries/candidates": [
        {
          encounter_id: "e1",
          patient_id: "p1",
          patient_name: "Synthetic Patient",
          mrn: "MRN-SYN-1",
          visit_date: "2031-01-02",
          clinician_name: "Dr Synthetic Ahmed",
          note_version_id: "nv1",
          redraft: true,
          missing_languages: ["en", "ur"],
          rejection_reasons: { en: "names a condition" },
        },
      ],
      "GET /api/reviews/queue": { items: [] },
      "POST /api/reviews/visit-summaries": { ...BASE, texts: [text("tx-en", "en", "- Tests ordered: a blood test", { previous_rejected: CHANGED })] },
    });
    renderApp("/staff/clinician/reviews");
    const row = await screen.findByTestId("review-candidate");
    await userEvent.click(within(row).getByRole("button", { name: "Draft again for Synthetic Patient" }));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ encounter_id: "e1" });
    const diff = await screen.findByTestId("review-diff");
    const ops = within(diff).getAllByRole("listitem").map((li) => li.dataset.op);
    expect(ops).toEqual(["-", "+"]);
    expect(diff.textContent).toContain("a blood test");
    expect(screen.getByTestId("review-prev").textContent).toContain("names a condition");
    expect(screen.queryByTestId("review-identical")).toBeNull();
  });

  it("an identical re-draft is flagged; Approve needs the confirmation and sends it", async () => {
    signInAs("clinician");
    const same = "- Tests ordered: a blood test";
    const { calls } = mockApi({
      "GET /api/reviews/visit-summaries/candidates": [],
      "GET /api/reviews/queue": {
        items: [{ ...BASE, texts: [text("tx-en", "en", same, { previous_rejected: { ...CHANGED, body: same, identical: true, changes: [] } })] }],
      },
      "POST /api/reviews/visit-summaries/texts/tx-en/approve": { item: { ...BASE, texts: [] }, delivered: true, sms: { sent: true, reason_code: null } },
    });
    renderApp("/staff/clinician/reviews");
    const panel = await screen.findByTestId("review-lang-en");
    expect(within(panel).getByTestId("review-identical").textContent).toContain("word for word the same");
    const approve = within(panel).getByRole("button", { name: "Approve English" }) as HTMLButtonElement;
    expect(approve.disabled).toBe(true);
    await userEvent.click(within(panel).getByTestId("review-confirm-same"));
    expect(approve.disabled).toBe(false);
    await userEvent.click(approve);
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")!.body).toEqual({ confirm_identical_to_rejected: true });
  });

  it("a card whose languages were all rejected offers Draft again", async () => {
    signInAs("clinician");
    mockApi({
      "GET /api/reviews/visit-summaries/candidates": [],
      "GET /api/reviews/queue": {
        items: [{ ...BASE, texts: [text("tx-en", "en", "x", { state: "rejected", rejection_reason: "names a condition" })] }],
      },
    });
    renderApp("/staff/clinician/reviews");
    const again = await screen.findByTestId("review-draft-again");
    expect(within(again).getByRole("button", { name: "Draft again" })).toBeTruthy();
  });
});

describe("D-3 the review queue is for clinicians only", () => {
  it("a nurse starts on Triage, has no Review queue link, and a direct URL shows one clean notice without calling the API", async () => {
    signInAs("nurse");
    const { calls } = mockApi({});
    renderApp("/staff/clinician/reviews");
    expect(await screen.findByTestId("clinicians-only")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Clinicians only" })).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Review queue" })).toBeNull();
    expect(screen.getByRole("link", { name: "Triage" })).toBeTruthy();
    expect(calls.some((c) => c.path.startsWith("/api/reviews"))).toBe(false);
    expect(screen.queryAllByRole("alert")).toHaveLength(0);
  });

  it("a nurse opening the clinician area lands on their home page (owner decision 2026-12-31), never on the review queue", async () => {
    signInAs("nurse");
    mockApi({});
    renderApp("/staff/clinician");
    await waitFor(() => expect(screen.getByTestId("location").textContent).toBe("/staff/clinician/home"));
  });

  it("front desk opening the review queue URL sees the Clinicians only notice", async () => {
    signInAs("front_desk");
    const { calls } = mockApi({});
    renderApp("/staff/clinician/reviews");
    expect(await screen.findByTestId("clinicians-only")).toBeTruthy();
    expect(calls.some((c) => c.path.startsWith("/api/reviews"))).toBe(false);
  });

  it("a clinician still sees Review queue in the menu", async () => {
    signInAs("clinician");
    mockApi({ "GET /api/reviews/visit-summaries/candidates": [], "GET /api/reviews/queue": { items: [] } });
    renderApp("/staff/clinician/triage");
    expect(await screen.findByRole("link", { name: "Review queue" })).toBeTruthy();
  });
});
