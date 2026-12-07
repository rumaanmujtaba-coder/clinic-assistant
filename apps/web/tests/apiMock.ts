import { vi } from "vitest";
import { USERS } from "./helpers";
import type { Role } from "../src/auth/roles";

// Route-based fake backend for page tests. Keys are "METHOD /api/path" (no query string).
// A handler returns a Response, or a plain value that is sent as JSON with status 200.
export interface Req {
  method: string;
  path: string;
  query: URLSearchParams;
  headers: Headers;
  body: unknown;
}
export type Handler = (req: Req) => unknown;

export const json = (body: unknown, status = 200) => Response.json(body, { status });

export function mockApi(routes: Record<string, Handler | object>) {
  const calls: Req[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://app.test");
    const headers = new Headers(init?.headers);
    const method = (init?.method ?? "GET").toUpperCase();
    const req: Req = {
      method,
      path: url.pathname,
      query: url.searchParams,
      headers,
      body: init?.body ? JSON.parse(String(init.body)) : undefined,
    };
    calls.push(req);
    if (url.pathname === "/api/auth/me") {
      const role = (headers.get("Authorization") ?? "").replace("Bearer tok-", "") as Role;
      return role in USERS ? json(USERS[role]) : json({}, 401);
    }
    const h = routes[`${method} ${url.pathname}`];
    if (h === undefined) return json({ detail: "not_found" }, 404);
    const out = typeof h === "function" ? await (h as Handler)(req) : h;
    return out instanceof Response ? out : json(out);
  });
  vi.stubGlobal("fetch", fetchMock);
  return { fetchMock, calls };
}

// ---- Synthetic fixtures (never real patient data) -----------------------------------------
export const SLOT = {
  id: "slot-1",
  provider_id: "prov-1",
  provider_name: "Dr Synthetic Ahmed",
  specialty: "general_practice",
  starts_at: "2031-03-10T05:00:00Z",
  ends_at: "2031-03-10T05:15:00Z",
};
// The PATIENT view of an appointment: administrative fields only (H12-C3, ADR 0022).
export const APPT = {
  id: "appt-1",
  slot_id: SLOT.id,
  provider_id: SLOT.provider_id,
  provider_name: SLOT.provider_name,
  starts_at: SLOT.starts_at,
  ends_at: SLOT.ends_at,
  location: { en: "Synthetic Clinic", ur: "مصنوعی کلینک" },
  status: "booked",
};
export const PUBLIC_ROUTES = {
  "GET /api/public/status": { assistant: "available", clinic_phone: "+92 51 0000000" },
  "GET /api/public/specialties": ["general_practice", "dermatology"],
  "GET /api/public/providers": [{ id: SLOT.provider_id, display_name: SLOT.provider_name, specialty: SLOT.specialty }],
  "GET /api/public/slots": [SLOT],
};
