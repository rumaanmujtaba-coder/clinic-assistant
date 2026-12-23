import { API_BASE } from "../auth/api";

// Small JSON client for the same-origin /api (CSP connect-src 'self'). Errors carry the HTTP
// status and the backend's `detail` code (e.g. 409 "slot_taken") so pages can show clear text.
export class ApiError extends Error {
  constructor(
    public readonly status: number,
    public readonly detail: string | null,
    /** A structured `detail` object (e.g. 409 {code: "check_blocked", reason_code, block_kind}). */
    public readonly info: Record<string, unknown> | null = null,
  ) {
    super(`${status}:${detail ?? ""}`);
  }
}

export interface ApiOptions {
  method?: "GET" | "POST" | "PUT";
  body?: unknown;
  staffToken?: string | null;
  patientToken?: string | null;
  /** Patient AI chat conversation token (X-Chat-Token); never in a URL. */
  chatToken?: string | null;
  query?: Record<string, string | undefined | null>;
  /** Accept header (default application/json); e.g. text/event-stream for streamed answers. */
  accept?: string;
  signal?: AbortSignal;
}

export async function apiRequest(path: string, opts: ApiOptions = {}): Promise<Response> {
  const headers = new Headers({ Accept: opts.accept ?? "application/json" });
  if (opts.body !== undefined) headers.set("Content-Type", "application/json");
  if (opts.staffToken) headers.set("Authorization", `Bearer ${opts.staffToken}`);
  // The patient session token travels only in this header: never in a URL (ADR 0019 §4).
  if (opts.patientToken) headers.set("X-Patient-Session", opts.patientToken);
  if (opts.chatToken) headers.set("X-Chat-Token", opts.chatToken);
  let url = `${API_BASE}${path}`;
  if (opts.query) {
    const q = new URLSearchParams();
    for (const [k, v] of Object.entries(opts.query)) if (v) q.set(k, v);
    const s = q.toString();
    if (s) url += `?${s}`;
  }
  let res: Response;
  try {
    res = await fetch(url, {
      method: opts.method ?? "GET",
      headers,
      body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      credentials: "same-origin",
      signal: opts.signal,
    });
  } catch (err) {
    if (opts.signal?.aborted) throw err;
    throw new ApiError(0, "network");
  }
  if (!res.ok) {
    let detail: string | null = null;
    let info: Record<string, unknown> | null = null;
    try {
      const b = (await res.json()) as { detail?: unknown };
      if (typeof b.detail === "string") detail = b.detail;
      else if (b.detail && typeof b.detail === "object" && !Array.isArray(b.detail)) {
        info = b.detail as Record<string, unknown>;
        if (typeof info.code === "string") detail = info.code;
      }
    } catch {
      /* no JSON body */
    }
    throw new ApiError(res.status, detail, info);
  }
  return res;
}

export async function apiJson<T>(path: string, opts: ApiOptions = {}): Promise<T> {
  const res = await apiRequest(path, opts);
  return (await res.json()) as T;
}
