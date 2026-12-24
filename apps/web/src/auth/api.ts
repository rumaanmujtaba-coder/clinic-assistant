import { isRole, type Role } from "./roles";

// All API calls are same-origin (/api/... through the nginx gateway, CSP connect-src 'self').
export const API_BASE = "/api";

export interface User {
  id: string;
  username: string;
  role: Role;
  displayName: string;
}

export class AuthError extends Error {
  constructor(public readonly kind: "invalid" | "locked" | "network") {
    super(kind);
  }
}

async function call(path: string, init: RequestInit = {}, token?: string): Promise<Response> {
  const headers = new Headers(init.headers);
  headers.set("Accept", "application/json");
  if (token) headers.set("Authorization", `Bearer ${token}`);
  try {
    return await fetch(`${API_BASE}${path}`, { ...init, headers, credentials: "same-origin" });
  } catch {
    throw new AuthError("network");
  }
}

export async function login(username: string, password: string): Promise<string> {
  const res = await call("/auth/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  if (res.status === 401 || res.status === 422) throw new AuthError("invalid");
  // L-2 (ADR 0039 §5): too many failed sign-ins for this username; it unlocks by itself.
  if (res.status === 429) throw new AuthError("locked");
  if (!res.ok) throw new AuthError("network");
  const body = (await res.json()) as { token?: unknown };
  if (typeof body.token !== "string") throw new AuthError("network");
  return body.token;
}

export async function me(token: string): Promise<User> {
  const res = await call("/auth/me", {}, token);
  if (res.status === 401) throw new AuthError("invalid");
  if (!res.ok) throw new AuthError("network");
  const b = (await res.json()) as Record<string, unknown>;
  if (typeof b.id !== "string" || typeof b.username !== "string" || !isRole(b.role)) {
    throw new AuthError("network");
  }
  return { id: b.id, username: b.username, role: b.role, displayName: String(b.display_name ?? b.username) };
}

export async function logout(token: string): Promise<void> {
  try {
    await call("/auth/logout", { method: "POST" }, token);
  } catch {
    /* the local session is cleared regardless */
  }
}
