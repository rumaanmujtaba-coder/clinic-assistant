import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AREA_HOME, AREA_ROLES, canAccess, homeArea, homePath, type Area, type Role } from "../src/auth/roles";
import { STAFF_NAV } from "../src/layouts/StaffLayout";
import { USERS, mockBackend, renderApp, signInAs } from "./helpers";

const ROLES: Role[] = ["patient", "front_desk", "nurse", "clinician", "admin"];
const AREAS: Area[] = ["patient", "frontdesk", "clinician", "admin", "components"];

afterEach(() => vi.unstubAllGlobals());

describe("role → area mapping", () => {
  it("patients see only the patient area; each staff role only its own area + gallery", () => {
    expect(AREAS.filter((a) => canAccess("patient", a))).toEqual(["patient"]);
    expect(AREAS.filter((a) => canAccess("front_desk", a))).toEqual(["frontdesk", "components"]);
    expect(AREAS.filter((a) => canAccess("nurse", a))).toEqual(["clinician", "components"]);
    expect(AREAS.filter((a) => canAccess("clinician", a))).toEqual(["clinician", "components"]);
    expect(AREAS.filter((a) => canAccess("admin", a))).toEqual(["admin", "components"]);
  });

  it("every role's home is an area it can access", () => {
    for (const r of ROLES) expect(canAccess(r, homeArea(r))).toBe(true);
  });

  it("the component gallery is staff only", () => {
    expect(AREA_ROLES.components).not.toContain("patient");
  });
});

describe("route guards (rendered app)", () => {
  it("signed out: every protected page redirects to /login", async () => {
    mockBackend();
    for (const area of AREAS) {
      const { unmount } = renderApp(AREA_HOME[area]);
      await waitFor(() => expect(screen.getByTestId("location").textContent).toBe("/login"));
      expect(screen.getByRole("heading", { level: 1 }).textContent).toBe("Sign in");
      unmount();
    }
  });

  for (const role of ROLES) {
    for (const area of AREAS) {
      const allowed = canAccess(role, area);
      it(`${role} → ${AREA_HOME[area]} ${allowed ? "is shown" : "redirects to own home"}`, async () => {
        mockBackend();
        signInAs(role);
        renderApp(AREA_HOME[area]);
        const expected = allowed ? AREA_HOME[area] : homePath(role);
        await waitFor(() => expect(screen.getByTestId("location").textContent).toBe(expected));
        await screen.findByRole("main");
      });
    }
  }

  it("front desk, clinicians and nurses land on their home page; admin and patients as before", () => {
    expect(ROLES.map(homePath)).toEqual(["/patient/chat", "/staff/frontdesk/home", "/staff/clinician/home", "/staff/clinician/home", "/staff/admin/health"]);
  });

  // The pages that used to be the landing pages keep their guards.
  for (const role of ROLES) {
    for (const [path, area] of [["/staff/frontdesk/queue", "frontdesk"], ["/staff/clinician/reviews", "clinician"]] as const) {
      const notice = role === "front_desk" && area === "clinician"; // D-3: "Clinicians only"
      const allowed = canAccess(role, area);
      it(`${role} → ${path} ${allowed ? "is shown" : notice ? "shows Clinicians only" : "redirects to own home"}`, async () => {
        mockBackend();
        signInAs(role);
        renderApp(path);
        await waitFor(() => expect(screen.getByTestId("location").textContent).toBe(allowed || notice ? path : homePath(role)));
        await screen.findByRole("main");
      });
    }
  }

  it("a patient never sees staff navigation; patient pages always show the AI disclosure", async () => {
    mockBackend();
    signInAs("patient");
    for (const path of ["/patient/chat", "/patient/booking", "/staff/admin/audit", "/staff/components"]) {
      const { unmount } = renderApp(path);
      const bar = await screen.findByTestId("ai-disclosure");
      expect(bar.textContent).toContain("You are talking to an AI assistant; a staff member can take over at any time.");
      // /patient/booking now redirects to the public web booking at /book (also a patient page).
      expect(screen.getByTestId("location").textContent).toMatch(/^\/(patient\/|book)/);
      const nav = screen.getByRole("navigation");
      expect(within(nav).queryByText(/queue|audit|components/i)).toBeNull();
      unmount();
    }
  });

  it("staff navigation lists only the role's own area", async () => {
    mockBackend();
    signInAs("front_desk");
    renderApp("/staff/frontdesk/queue");
    const nav = await screen.findByRole("navigation");
    const links = within(nav).getAllByRole("link").map((a) => a.getAttribute("href"));
    expect(links).toEqual([...STAFF_NAV.frontdesk.map((i) => i.to), "/staff/components"]);
    expect(screen.queryByTestId("ai-disclosure")).toBeNull();
  });

  it("an invalid session token signs out to /login", async () => {
    mockBackend();
    window.sessionStorage.setItem("clinic.session.v1", "tok-bogus");
    renderApp("/staff/admin/health");
    await waitFor(() => expect(screen.getByTestId("location").textContent).toBe("/login"));
    expect(window.sessionStorage.getItem("clinic.session.v1")).toBeNull();
  });
});

describe("login", () => {
  it("signs in against /api/auth/login, then routes by role", async () => {
    const fetchMock = mockBackend({ clinician: "pw-synthetic" });
    renderApp("/login");
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Username"), "clinician");
    await user.type(screen.getByLabelText("Password"), "pw-synthetic");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(screen.getByTestId("location").textContent).toBe("/staff/clinician/home"));
    // + the clinician nav's "assigned to me" badge count (owner items E-y / E-z) and the home
    // page's three lists (owner decision 2026-12-31)
    expect(fetchMock.mock.calls.map((c) => String(c[0])).sort()).toEqual(
      ["/api/auth/login", "/api/auth/me", "/api/escalations/assigned/count", "/api/escalations/clinician", "/api/reviews/queue", "/api/triage/drafts"].sort(),
    );
    expect(screen.getByText(`Signed in as ${USERS.clinician.display_name}`)).toBeTruthy();
  });

  it("shows a text error on wrong credentials and stays on /login", async () => {
    mockBackend({ admin: "right" });
    renderApp("/login");
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Username"), "admin");
    await user.type(screen.getByLabelText("Password"), "wrong");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    expect((await screen.findByRole("alert")).textContent).toContain("The username or password is not correct.");
    expect(screen.getByTestId("location").textContent).toBe("/login");
  });

  it("returns to the requested page after login only if the role may see it", async () => {
    mockBackend({ admin: "pw" });
    renderApp("/staff/clinician/escalations");
    await waitFor(() => expect(screen.getByTestId("location").textContent).toBe("/login"));
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Username"), "admin");
    await user.type(screen.getByLabelText("Password"), "pw");
    await user.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(screen.getByTestId("location").textContent).toBe("/staff/admin/health"));
  });

  it("sign out clears the session and returns to /login", async () => {
    mockBackend();
    signInAs("admin");
    renderApp("/staff/admin/health");
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(screen.getByTestId("location").textContent).toBe("/login"));
    expect(window.sessionStorage.getItem("clinic.session.v1")).toBeNull();
  });
});
