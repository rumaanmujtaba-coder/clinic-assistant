// Role → area mapping for the web app (ADR 0019 §5). The router only decides what to SHOW;
// authorisation is enforced by the API and the database (ADR 0006), never by the UI alone.
export type Role = "patient" | "front_desk" | "nurse" | "clinician" | "admin";
export type Area = "patient" | "frontdesk" | "clinician" | "admin" | "components";

export const STAFF_ROLES: readonly Role[] = ["front_desk", "nurse", "clinician", "admin"];

// Who may open each area. A patient sees only patient pages; each staff role sees only its
// own area, plus the component gallery (staff only).
export const AREA_ROLES: Record<Area, readonly Role[]> = {
  patient: ["patient"],
  frontdesk: ["front_desk"],
  clinician: ["clinician", "nurse"], // nurses review in the clinician workspace (ADR 0019 §5)
  admin: ["admin"],
  components: STAFF_ROLES,
};

export const AREA_HOME: Record<Area, string> = {
  patient: "/patient/chat",
  frontdesk: "/staff/frontdesk/queue",
  clinician: "/staff/clinician/reviews",
  admin: "/staff/admin/health",
  components: "/staff/components",
};

export function homeArea(role: Role): Area {
  switch (role) {
    case "patient":
      return "patient";
    case "front_desk":
      return "frontdesk";
    case "nurse":
    case "clinician":
      return "clinician";
    case "admin":
      return "admin";
  }
}

// Pages inside an area that only some of its roles may use (D-3, ADR 0039 §3). The review queue
// is for clinicians only (the API refuses nurses); a nurse therefore starts on Triage and never
// sees "Review queue" in the menu.
export const PAGE_ROLES: Record<string, readonly Role[]> = {
  "/staff/clinician/reviews": ["clinician"],
};

export function canSeePage(role: Role, path: string): boolean {
  const only = PAGE_ROLES[path];
  return !only || only.includes(role);
}

export function homePath(role: Role): string {
  if (role === "nurse") return "/staff/clinician/triage";
  return AREA_HOME[homeArea(role)];
}

export function canAccess(role: Role, area: Area): boolean {
  return AREA_ROLES[area].includes(role);
}

export function isRole(v: unknown): v is Role {
  return v === "patient" || v === "front_desk" || v === "nurse" || v === "clinician" || v === "admin";
}
