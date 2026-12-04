import { render } from "@testing-library/react";
import { MemoryRouter, useLocation } from "react-router";
import { vi } from "vitest";
import { App } from "../src/App";
import { AuthProvider } from "../src/auth/AuthProvider";
import { I18nProvider } from "../src/i18n/I18nProvider";
import type { Role } from "../src/auth/roles";

export const USERS: Record<Role, { id: string; username: string; role: Role; display_name: string }> = {
  patient: { id: "00000000-0000-4000-8000-000000000001", username: "patient.syn000001", role: "patient", display_name: "Synthetic Patient" },
  front_desk: { id: "00000000-0000-4000-8000-000000000002", username: "frontdesk", role: "front_desk", display_name: "Front Desk" },
  nurse: { id: "00000000-0000-4000-8000-000000000003", username: "nurse", role: "nurse", display_name: "Nurse" },
  clinician: { id: "00000000-0000-4000-8000-000000000004", username: "clinician", role: "clinician", display_name: "Clinician" },
  admin: { id: "00000000-0000-4000-8000-000000000005", username: "admin", role: "admin", display_name: "Administrator" },
};

// Fake backend: /api/auth/me answers for the token "tok-<role>"; /api/auth/login issues it.
export function mockBackend(passwords: Partial<Record<string, string>> = {}) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    const headers = new Headers(init?.headers);
    if (url === "/api/auth/me") {
      const tok = headers.get("Authorization")?.replace("Bearer ", "") ?? "";
      const role = tok.replace(/^tok-/, "") as Role;
      if (!(role in USERS)) return new Response("{}", { status: 401 });
      return Response.json(USERS[role]);
    }
    if (url === "/api/auth/login") {
      const body = JSON.parse(String(init?.body)) as { username: string; password: string };
      const user = Object.values(USERS).find((u) => u.username === body.username);
      if (!user || passwords[body.username] !== body.password) return new Response("{}", { status: 401 });
      return Response.json({ token: `tok-${user.role}`, token_type: "bearer", expires_at: "2026-12-05T00:00:00Z", role: user.role });
    }
    if (url === "/api/auth/logout") return new Response(null, { status: 204 });
    return new Response("{}", { status: 404 });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

export function signInAs(role: Role) {
  window.sessionStorage.setItem("clinic.session.v1", `tok-${role}`);
}

export function LocationProbe() {
  const loc = useLocation();
  return <output data-testid="location">{loc.pathname}</output>;
}

export function renderApp(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <I18nProvider>
        <AuthProvider>
          <App />
          <LocationProbe />
        </AuthProvider>
      </I18nProvider>
    </MemoryRouter>,
  );
}
