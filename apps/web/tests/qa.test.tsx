import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { parseSse } from "../src/api/qa";
import { json, mockApi } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

// Clinician Q&A (Phase 11). Synthetic data only. The answer is a clinician-only AI draft; every
// claim links to its source, unsupported claims are flagged in text, and one patient's answer
// never appears under another patient.
afterEach(() => vi.unstubAllGlobals());
beforeEach(() => window.sessionStorage.clear());

const PATIENTS = [
  { id: "p1", name: "Synthetic Patient A", mrn: "SYN-000001", date_of_birth: "1980-01-31" },
  { id: "p2", name: "Synthetic Patient B", mrn: "SYN-000002", date_of_birth: "1975-06-15" },
];
const opened = (p: (typeof PATIENTS)[number], extra: object = {}) => ({
  patient: { id: p.id, name: p.name, mrn: p.mrn },
  records: 12,
  chunks: 40,
  cached: false,
  search: "hybrid",
  notices: [],
  ...extra,
});
const FINAL = {
  answer_id: "ans-1",
  not_in_record: false,
  answer: "Last HbA1c was 7.9% on 2030-11-02. Metformin 500 mg twice daily.",
  claims: [
    { text: "Last HbA1c was 7.9% on 2030-11-02.", supported: true, citations: [{ record_id: "lab-1", table: "lab_results", label: "Lab 2030-11-02" }] },
    { text: "Metformin 500 mg twice daily.", supported: false, citations: [{ record_id: "med-1", table: "medications", label: "Medication list" }] },
  ],
  removed_citations: 1,
  flags: ["unsupported_claim"],
  first_token_ms: 420,
};
const RECORD = { id: "lab-1", table: "lab_results", date: "2030-11-02", title: "HbA1c (synthetic)", text: "Synthetic lab note: HbA1c 7.9 %.", fields: { test: "HbA1c", value: "7.9 %" } };

const sse = (events: [string, unknown][]) => events.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join("");
const sseResponse = (body: string | ReadableStream<Uint8Array>) => new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });

/** A stream the test pushes into by hand, to see the in-between (draft) state. */
function controlledStream() {
  let ctl!: ReadableStreamDefaultController<Uint8Array>;
  const stream = new ReadableStream<Uint8Array>({ start: (c) => (ctl = c) });
  const enc = new TextEncoder();
  return { stream, push: (s: string) => ctl.enqueue(enc.encode(s)), close: () => ctl.close() };
}

const BASE = {
  "GET /api/qa/patients": PATIENTS,
  "POST /api/qa/patients/p1/open": opened(PATIENTS[0]),
  "POST /api/qa/patients/p2/open": opened(PATIENTS[1]),
};

async function openPatient(name = "Synthetic Patient A") {
  const hits = await screen.findAllByTestId("qa-hit");
  await userEvent.click(hits.find((h) => h.textContent?.includes(name))!);
  return screen.findByTestId("qa-selected");
}

async function askQuestion(q = "When was the last HbA1c?") {
  await userEvent.type(screen.getByLabelText("Your question about this patient"), q);
  await userEvent.click(screen.getByRole("button", { name: "Ask" }));
}

describe("SSE parsing", () => {
  it("splits blocks on blank lines, keeps an incomplete tail, handles CRLF and multi-line data", () => {
    const a = parseSse('event: token\ndata: {"text":"Hel"}\n\nevent: tok');
    expect(a.events).toEqual([{ event: "token", data: '{"text":"Hel"}' }]);
    expect(a.rest).toBe("event: tok");
    const b = parseSse(`${a.rest}en\r\ndata: {"text":\r\ndata: "lo"}\r\n\r\n: comment\n\n`);
    expect(b.events).toEqual([{ event: "token", data: '{"text":\n"lo"}' }]);
    expect(b.rest).toBe("");
  });
});

describe("clinician Q&A page", () => {
  it("is in the staff navigation for clinicians and nurses", async () => {
    for (const role of ["clinician", "nurse"] as const) {
      signInAs(role);
      mockApi(BASE);
      const view = renderApp("/staff/clinician/reviews");
      const nav = await screen.findByRole("navigation");
      expect(within(nav).getByRole("link", { name: "Ask the record" }).getAttribute("href")).toBe("/staff/clinician/qa");
      view.unmount();
    }
  });

  it("is not open to the front desk", async () => {
    signInAs("front_desk");
    const { calls } = mockApi({ ...BASE, "GET /api/frontdesk/queue": [] });
    renderApp("/staff/clinician/qa");
    await waitFor(() => expect(screen.getByTestId("location").textContent).toBe("/staff/frontdesk/queue"));
    expect(screen.queryByTestId("qa-picker")).toBeNull();
    expect(calls.some((c) => c.path.startsWith("/api/qa/"))).toBe(false);
  });

  it("shows the disclosure; Ask is disabled until exactly one patient is open", async () => {
    signInAs("clinician");
    const { calls } = mockApi(BASE);
    renderApp("/staff/clinician/qa");
    expect(await screen.findByTestId("qa-disclosure")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Ask" }) as HTMLButtonElement).disabled).toBe(true);
    const sel = await openPatient();
    expect(within(sel).getByText("Synthetic Patient A")).toBeTruthy();
    expect(within(sel).getByText("SYN-000001")).toBeTruthy();
    expect(screen.queryByTestId("qa-picker")).toBeNull();
    expect(calls.find((c) => c.method === "POST")!.path).toBe("/api/qa/patients/p1/open");
    expect(calls.find((c) => c.path === "/api/qa/patients")!.headers.get("Authorization")).toBe("Bearer tok-clinician");
    expect((screen.getByRole("button", { name: "Ask" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("streams a draft with a polite 'Checking citations…' status, then shows the verified claims", async () => {
    signInAs("clinician");
    const s = controlledStream();
    const { calls } = mockApi({ ...BASE, "POST /api/qa/ask": () => sseResponse(s.stream) });
    renderApp("/staff/clinician/qa");
    await openPatient();
    await askQuestion();
    const ask = calls.find((c) => c.path === "/api/qa/ask")!;
    expect(ask.body).toEqual({ patient_id: "p1", question: "When was the last HbA1c?" });
    expect(ask.headers.get("Accept")).toBe("text/event-stream");
    expect(ask.headers.get("Authorization")).toBe("Bearer tok-clinician");

    await act(async () => s.push(sse([["token", { text: "Last HbA1c " }]]) + 'event: token\ndata: {"text":"was 7.9%"}'));
    const status = screen.getByTestId("qa-status");
    expect(status.getAttribute("aria-live")).toBe("polite");
    await waitFor(() => expect(status.textContent).toBe("Checking citations…"));
    await waitFor(() => expect(screen.getByTestId("qa-draft").textContent).toContain("Last HbA1c"));
    expect((screen.getByRole("button", { name: "Ask" }) as HTMLButtonElement).disabled).toBe(true);
    await act(async () => s.push("\n\n"));
    await waitFor(() => expect(screen.getByTestId("qa-draft").textContent).toContain("Last HbA1c was 7.9%"));

    await act(async () => {
      s.push(sse([["final", FINAL]]));
      s.close();
    });
    const claims = await screen.findAllByTestId("qa-claim");
    expect(screen.queryByTestId("qa-draft")).toBeNull();
    expect(claims).toHaveLength(2);
    expect(within(claims[0]).getByRole("button", { name: "Open source record: Lab 2030-11-02" })).toBeTruthy();
    expect(within(claims[0]).queryByTestId("qa-unsupported")).toBeNull();
    expect(within(claims[1]).getByTestId("qa-unsupported").textContent).toContain("Not supported by the cited record — verify in the chart");
    expect(screen.getByTestId("qa-removed").textContent).toContain("1 citation(s)");
    expect(status.textContent).not.toBe("Checking citations…");
    expect((screen.getByRole("button", { name: "Ask" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("shows a distinct 'Not in record' state without citations", async () => {
    signInAs("nurse");
    mockApi({
      ...BASE,
      "POST /api/qa/ask": () => sseResponse(sse([["final", { ...FINAL, not_in_record: true, answer: "", claims: [], removed_citations: 0, flags: [] }]])),
    });
    renderApp("/staff/clinician/qa");
    await openPatient();
    await askQuestion("Any allergy to penicillin?");
    const nir = await screen.findByTestId("qa-not-in-record");
    expect(within(nir).getByText("Not in record")).toBeTruthy();
    expect(within(nir).getByText("The approved records for this patient do not answer this question.")).toBeTruthy();
    expect(screen.queryAllByTestId("qa-citation")).toHaveLength(0);
  });

  it("a citation opens the source record; focus moves to its heading, Escape closes and returns focus", async () => {
    signInAs("clinician");
    const { calls } = mockApi({
      ...BASE,
      "POST /api/qa/ask": () => sseResponse(sse([["final", FINAL]])),
      "GET /api/qa/patients/p1/records/lab_results/lab-1": RECORD,
    });
    renderApp("/staff/clinician/qa");
    await openPatient();
    await askQuestion();
    const chip = await screen.findByRole("button", { name: "Open source record: Lab 2030-11-02" });
    await userEvent.click(chip);
    const panel = await screen.findByTestId("qa-source");
    expect(await within(panel).findByText("HbA1c (synthetic)")).toBeTruthy();
    expect(within(panel).getByTestId("qa-source-text").textContent).toBe(RECORD.text);
    expect(within(panel).getByText("7.9 %")).toBeTruthy();
    expect(calls.some((c) => c.path === "/api/qa/patients/p1/records/lab_results/lab-1")).toBe(true);
    await waitFor(() => expect(document.activeElement).toBe(within(panel).getByRole("heading", { level: 2 })));
    await userEvent.keyboard("{Escape}");
    expect(screen.queryByTestId("qa-source")).toBeNull();
    expect(document.activeElement).toBe(chip);
    // The close button works the same way.
    await userEvent.click(chip);
    await userEvent.click(await screen.findByRole("button", { name: "Close source" }));
    expect(screen.queryByTestId("qa-source")).toBeNull();
    expect(document.activeElement).toBe(chip);
  });

  it("changing patient clears the question, the answer and the source panel", async () => {
    signInAs("clinician");
    mockApi({
      ...BASE,
      "POST /api/qa/ask": () => sseResponse(sse([["final", FINAL]])),
      "GET /api/qa/patients/p1/records/lab_results/lab-1": RECORD,
    });
    renderApp("/staff/clinician/qa");
    await openPatient();
    await askQuestion();
    await userEvent.click(await screen.findByRole("button", { name: "Open source record: Lab 2030-11-02" }));
    await screen.findByTestId("qa-source");
    await userEvent.click(screen.getByRole("button", { name: "Change patient" }));
    expect(screen.queryByTestId("qa-source")).toBeNull();
    expect(screen.queryAllByTestId("qa-claim")).toHaveLength(0);
    expect((screen.getByLabelText("Your question about this patient") as HTMLTextAreaElement).value).toBe("");
    const sel = await openPatient("Synthetic Patient B");
    expect(within(sel).getByText("SYN-000002")).toBeTruthy();
    expect(screen.queryAllByTestId("qa-claim")).toHaveLength(0);
    expect((screen.getByLabelText("Your question about this patient") as HTMLTextAreaElement).value).toBe("");
  });

  it("a stream still running when the patient changes never shows under the new patient", async () => {
    signInAs("clinician");
    const s = controlledStream();
    mockApi({ ...BASE, "POST /api/qa/ask": () => sseResponse(s.stream) });
    renderApp("/staff/clinician/qa");
    await openPatient();
    await askQuestion();
    await act(async () => s.push(sse([["token", { text: "Patient A draft" }]])));
    await screen.findByTestId("qa-draft");
    await userEvent.click(screen.getByRole("button", { name: "Change patient" }));
    await openPatient("Synthetic Patient B");
    await act(async () => {
      try {
        s.push(sse([["final", FINAL]]));
      } catch {
        /* the aborted stream may already be closed */
      }
    });
    expect(screen.queryByTestId("qa-draft")).toBeNull();
    expect(screen.queryAllByTestId("qa-claim")).toHaveLength(0);
  });

  it("an llm_unavailable error shows a friendly message and drops the unverified draft", async () => {
    signInAs("clinician");
    mockApi({
      ...BASE,
      "POST /api/qa/ask": () => sseResponse(sse([["token", { text: "partial" }], ["error", { code: "llm_unavailable", message: "x" }]])),
    });
    renderApp("/staff/clinician/qa");
    await openPatient();
    await askQuestion();
    expect((await screen.findByRole("alert")).textContent).toContain("AI answers are temporarily unavailable. Open the patient's chart directly.");
    expect(screen.queryByTestId("qa-draft")).toBeNull();
  });

  it("a stream that ends without a final answer is an error, not an answer", async () => {
    signInAs("clinician");
    mockApi({ ...BASE, "POST /api/qa/ask": () => sseResponse(sse([["token", { text: "half an answer" }]])) });
    renderApp("/staff/clinician/qa");
    await openPatient();
    await askQuestion();
    expect((await screen.findByRole("alert")).textContent).toContain("Something went wrong while answering.");
    expect(screen.queryByText("half an answer")).toBeNull();
  });

  it("HTTP 403 on ask is explained; an empty question is not sent", async () => {
    signInAs("clinician");
    const { calls } = mockApi({ ...BASE, "POST /api/qa/ask": () => json({ detail: "forbidden" }, 403) });
    renderApp("/staff/clinician/qa");
    await openPatient();
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(screen.getByText("Type a question first.")).toBeTruthy();
    expect(calls.some((c) => c.path === "/api/qa/ask")).toBe(false);
    await askQuestion();
    expect((await screen.findByRole("alert")).textContent).toContain("Only clinicians and nurses");
  });

  it("keyword-only search and server notices are shown on the selected patient", async () => {
    signInAs("clinician");
    mockApi({ ...BASE, "POST /api/qa/patients/p1/open": opened(PATIENTS[0], { search: "keyword_only", notices: ["Synthetic notice: 2 records pending approval."] }) });
    renderApp("/staff/clinician/qa");
    const sel = await openPatient();
    expect(within(sel).getByTestId("qa-keyword-only")).toBeTruthy();
    expect(within(sel).getByText("Synthetic notice: 2 records pending approval.")).toBeTruthy();
  });
});
