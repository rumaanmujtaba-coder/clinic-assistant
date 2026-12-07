import { apiJson, apiRequest } from "./http";

// Clinician Q&A over ONE patient's approved records (Phase 11). Staff bearer token, clinician or
// nurse; the server refuses other roles (403) and is the authority on what each role may read.
// Answers are AI drafts for a clinician only: never shown to a patient (rule 1), and every claim
// carries citations to the source record so the clinician can verify it (rule 4).
export interface QaPatientHit {
  id: string;
  name: string;
  mrn: string;
  date_of_birth: string;
}

export interface QaOpenResult {
  patient: { id: string; name: string; mrn: string };
  records: number;
  chunks: number;
  cached: boolean;
  search: "hybrid" | "keyword_only";
  notices: string[];
}

export interface QaCitation {
  record_id: string;
  table: string;
  label: string;
}

export interface QaClaim {
  text: string;
  supported: boolean;
  citations: QaCitation[];
}

export interface QaFinal {
  answer_id: string;
  not_in_record: boolean;
  answer: string;
  claims: QaClaim[];
  removed_citations: number;
  flags: string[];
  first_token_ms: number | null;
}

export type QaErrorCode = "llm_unavailable" | "search_unavailable" | "patient_not_open" | "bad_request" | "internal";
export const QA_ERROR_CODES: readonly QaErrorCode[] = ["llm_unavailable", "search_unavailable", "patient_not_open", "bad_request", "internal"];

export interface QaRecord {
  id: string;
  table: string;
  date: string;
  title: string;
  text: string;
  fields: Record<string, string>;
}

type Tok = string | null;
const enc = encodeURIComponent;

export const searchQaPatients = (tok: Tok, q: string) =>
  apiJson<QaPatientHit[]>("/qa/patients", { staffToken: tok, query: { q: q || undefined } });

export const openQaPatient = (tok: Tok, patientId: string) =>
  apiJson<QaOpenResult>(`/qa/patients/${enc(patientId)}/open`, { method: "POST", staffToken: tok });

export const getQaRecord = (tok: Tok, patientId: string, table: string, recordId: string) =>
  apiJson<QaRecord>(`/qa/patients/${enc(patientId)}/records/${enc(table)}/${enc(recordId)}`, { staffToken: tok });

// ---- Server-Sent Events over a POST -----------------------------------------------------------
// EventSource only does GET, so the fetch body is parsed by hand: events are blocks separated by
// a blank line; each block has `event: <name>` and one or more `data: <text>` lines.
export interface SseEvent {
  event: string;
  data: string;
}

/** Split buffered text into complete events; `rest` is an incomplete trailing block. */
export function parseSse(buffer: string): { events: SseEvent[]; rest: string } {
  const text = buffer.replace(/\r\n?/g, "\n");
  const blocks = text.split("\n\n");
  const rest = blocks.pop() ?? "";
  const events: SseEvent[] = [];
  for (const block of blocks) {
    let event = "message";
    const data: string[] = [];
    for (const line of block.split("\n")) {
      if (line === "" || line.startsWith(":")) continue;
      const i = line.indexOf(":");
      const field = i < 0 ? line : line.slice(0, i);
      let value = i < 0 ? "" : line.slice(i + 1);
      if (value.startsWith(" ")) value = value.slice(1);
      if (field === "event") event = value;
      else if (field === "data") data.push(value);
    }
    if (data.length > 0) events.push({ event, data: data.join("\n") });
  }
  return { events, rest };
}

export type QaStreamEvent =
  | { type: "token"; text: string }
  | { type: "final"; final: QaFinal }
  | { type: "error"; code: QaErrorCode; message: string };

function toStreamEvent(e: SseEvent): QaStreamEvent | null {
  let data: unknown;
  try {
    data = JSON.parse(e.data);
  } catch {
    return { type: "error", code: "internal", message: "unparseable event" };
  }
  const d = (data ?? {}) as Record<string, unknown>;
  if (e.event === "token") return typeof d.text === "string" ? { type: "token", text: d.text } : null;
  if (e.event === "final") {
    const f = d as unknown as QaFinal;
    return { type: "final", final: { ...f, claims: Array.isArray(f.claims) ? f.claims : [], flags: Array.isArray(f.flags) ? f.flags : [], removed_citations: Number(f.removed_citations) || 0 } };
  }
  if (e.event === "error") {
    const code = QA_ERROR_CODES.includes(d.code as QaErrorCode) ? (d.code as QaErrorCode) : "internal";
    return { type: "error", code, message: typeof d.message === "string" ? d.message : "" };
  }
  return null; // unknown event names are ignored
}

/**
 * POST /qa/ask and deliver each event to `onEvent`. HTTP failures throw ApiError (403, 404, …).
 * A stream that ends without a `final` or `error` event is reported as an `internal` error, so
 * an unverified draft is never left looking like an answer.
 */
export async function askQa(tok: Tok, patientId: string, question: string, onEvent: (e: QaStreamEvent) => void, signal?: AbortSignal): Promise<void> {
  const res = await apiRequest("/qa/ask", {
    method: "POST",
    staffToken: tok,
    body: { patient_id: patientId, question },
    accept: "text/event-stream",
    signal,
  });
  let done = false;
  const emit = (events: SseEvent[]) => {
    for (const raw of events) {
      if (done) return;
      const e = toStreamEvent(raw);
      if (!e) continue;
      if (e.type !== "token") done = true;
      onEvent(e);
    }
  };
  let buffer = "";
  if (res.body) {
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    for (;;) {
      const { value, done: end } = await reader.read();
      if (end) break;
      buffer += decoder.decode(value, { stream: true });
      const parsed = parseSse(buffer);
      buffer = parsed.rest;
      emit(parsed.events);
      if (done) {
        void reader.cancel().catch(() => undefined);
        return;
      }
    }
    buffer += decoder.decode();
  } else {
    buffer = await res.text();
  }
  emit(parseSse(`${buffer}\n\n`).events);
  if (!done) onEvent({ type: "error", code: "internal", message: "stream ended early" });
}
