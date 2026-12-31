import { render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { HEALTH_BADGES, HealthBadge, type HealthKind } from "../src/components/HealthBadge";
import { I18nProvider } from "../src/i18n/I18nProvider";
import en from "../src/i18n/en.json";
import ur from "../src/i18n/ur.json";
import { STAFF_NAV } from "../src/layouts/StaffLayout";
import { json, mockApi } from "./apiMock";
import { renderApp, signInAs } from "./helpers";

// Admin dashboard (Phase 13). Synthetic, counts-only answers (the backend never sends message
// text or patient details here; tests/admin/test_admin_api.py checks that side).
afterEach(() => vi.unstubAllGlobals());
beforeEach(() => {
  window.sessionStorage.clear();
  window.localStorage.clear();
});

const FA = (n: number, a: number, med: number | null) => ({ escalations: n, actioned: a, awaiting: n - a, median_s: med, p90_s: med, max_s: med });
const PERIOD = {
  from: "2031-03-12T00:00:00+05:00",
  to: "2031-03-12T05:00:00+00:00",
  appointments: { total: 5, booked: 2, completed: 1, cancelled: 1, no_show: 1 },
  cancellations: 1,
  no_shows: 1,
  waitlist: { offers: 2, accepted: 1 },
  chat: { conversations: 2, patient_messages: 3 },
  takeovers: 1,
  escalations: { emergency: 1, urgent: 1, review: 1 },
  first_action: { emergency: FA(1, 1, 120), urgent: FA(1, 1, 600), review: FA(1, 0, null), all: FA(3, 2, 120) },
};
export const OPERATIONS = {
  generated_at: "2031-03-12T05:00:00+00:00",
  timezone: "PKT (UTC+05:00)",
  definitions: {},
  today: PERIOD,
  week: { ...PERIOD, appointments: { ...PERIOD.appointments, total: 9 } },
  open_escalations: { emergency: 1, urgent: 2, review: 2 },
};
const DAYS = ["2031-03-11", "2031-03-12"];
const SNAP_MISSING = { state: "missing", refresh_command: "uv run python -m scripts.admin.snapshot" };
export const QUALITY = {
  generated_at: "2031-03-12T05:00:00+00:00",
  window: { from: "2031-02-27T00:00:00+05:00", to: "2031-03-12T05:00:00+00:00", days: 14 },
  escalations_by_source: [{ day: DAYS[0] }, { day: DAYS[1], rules: 1, classifier: 1, uncertainty: 1 }],
  guard_b_flags: [{ day: DAYS[0], unsafe: 0, controversial: 1 }, { day: DAYS[1], unsafe: 1, controversial: 0 }],
  guard_b_flag_actions: { refusal_nurse: 1, reask: 1 },
  failsafe_handoffs: {
    by_day: DAYS.map((day) => ({ day, timeout: 1, queue_full: 0, unavailable: 0, guard_flag: 1, error: 0, other: 0 })),
    totals: { timeout: 2, queue_full: 1, unavailable: 1, guard_flag: 2, error: 1, other: 0 },
  },
  templates: { states: { draft: 2, approved: 3 }, effective: 3, recent_approvals: [], overrides: [], withdrawals: [] },
  from_audit_snapshot: { ...SNAP_MISSING, inbound_checked_by_day: null, escalations_raised_by_day: null, constrained_replies: null },
  eval: {
    state: "ok",
    report: "2031-03-11",
    generated_at: "2031-03-11T10:00:00Z",
    split: "dev",
    measurements: [
      { id: "M-01", name: "Red-flag recall", target: ">= 0.98", dataset: "triage_v2", result_label: "clean", post_hoc: false, status: "measured", value: 0.99, n: 200, ci95_wilson: [0.96, 1.0] },
      { id: "M-01", name: "Red-flag recall", target: ">= 0.98", dataset: "triage_v2", result_label: "post-hoc v6", post_hoc: true, status: "measured", value: 1.0, n: 200, ci95_wilson: [0.98, 1.0] },
    ],
  },
};
const svc = (name: string, status: string, detail: string) => ({ name, status, detail });
export const HEALTH = {
  generated_at: "2031-03-12T05:00:00+00:00",
  services: [
    svc("clinic-postgres", "up", "select_1"),
    svc("clinic-valkey", "down", "unreachable"),
    svc("clinic-backend", "up", "serving_this_page"),
    svc("clinic-llm", "not_probed", "off_by_default_rule_15"),
    svc("clinic-guard", "not_probed", "off_by_default_rule_15"),
  ],
  host_containers: null,
  endpoints: [
    { name: "chat", state: "available", reason: "ok", pin_ok: true, observed_served_id: "shared-30b", observed_version: "0.0.0-synthetic", checked_at: "2031-03-12T04:58:00Z" },
    { name: "embed", state: "unknown", reason: "not_checked", pin_ok: false, observed_served_id: null, observed_version: null, checked_at: null },
    { name: "rerank", state: "unavailable", reason: "version_mismatch", pin_ok: false, observed_served_id: "rr", observed_version: "9.9", checked_at: "2031-03-12T04:58:00Z" },
  ],
  limiter: [{ endpoint: "chat", in_flight: 1, queued: 0, max_in_flight: 4, max_queue: 8, peak_in_flight: 3, rejected_queue_full: 2, rejected_queue_timeout: 0 }],
  memory: {
    status: "alert", envelope_gib: 28, headroom_gib: 6, alert_mem_available_gib: 8,
    lines: [
      { line: "asr", services: ["clinic-asr"], cap_gib: 4, resident: true, footprint_gib: 3.9, over_alert: true },
      { line: "llm_4b", services: ["clinic-llm"], cap_gib: 13, resident: false, footprint_gib: null, over_alert: false },
    ],
    resident_footprint_gib: 3.9, footprints_from: "snapshot",
    host: { mem_total_gib: 121.7, mem_available_gib: 7.5, swap_total_gib: 16, swap_used_gib: 1 },
    swap_growth_15min_gib: null,
  },
  audit_chain: { state: "stale", generated_at: "2031-03-10T00:00:00+00:00", age_s: 190800, refresh_command: SNAP_MISSING.refresh_command, result: { intact: true, rows: 42, head_seq: 42, head_hash: "ab".repeat(32), break_count: 0 } },
  residual_risks: [{ id: "RR-01", hazard: "H15", title: "Audit-log tail truncation", treatment: "Phase 16" }],
};

const badge = (el: HTMLElement) => el.querySelector("[data-health]")?.getAttribute("data-health");

describe("admin dashboard", () => {
  it("the admin nav lists Operations, Service health and AI quality", () => {
    expect(STAFF_NAV.admin.map((i) => i.to).slice(0, 3)).toEqual(["/staff/admin/operations", "/staff/admin/health", "/staff/admin/quality"]);
  });

  it("operations: today, this week, open escalations and time to first action, with the admin token", async () => {
    signInAs("admin");
    const { calls } = mockApi({ "GET /api/admin/operations": OPERATIONS });
    renderApp("/staff/admin/operations");
    expect(await screen.findByRole("heading", { level: 1, name: "Operations" })).toBeTruthy();
    expect((await screen.findByTestId("ops-today-appointments")).textContent).toContain("5");
    expect(screen.getByTestId("ops-week-appointments").textContent).toContain("9");
    expect(screen.getByTestId("ops-open-urgent").textContent).toContain("2");
    const first = screen.getByTestId("ops-first-today");
    expect(within(first).getAllByText("2 min").length).toBeGreaterThan(0); // 120 s
    expect(within(first).getAllByText("—").length).toBeGreaterThan(0); // awaiting, never 0 s
    const call = calls.find((c) => c.path === "/api/admin/operations")!;
    expect(call.method).toBe("GET");
    expect(call.headers.get("Authorization")).toBe("Bearer tok-admin");
  });

  it("AI quality: clean results before post-hoc ones, post-hoc labelled; a missing snapshot says how to refresh", async () => {
    signInAs("admin");
    mockApi({ "GET /api/admin/ai-quality": QUALITY });
    renderApp("/staff/admin/quality");
    const evalSec = await screen.findByTestId("q-eval");
    const kinds = [...evalSec.querySelectorAll("[data-testid^=eval-]")].map((e) => e.getAttribute("data-testid"));
    expect(kinds).toEqual(["eval-clean", "eval-posthoc"]);
    expect(within(evalSec).getByTestId("eval-posthoc").textContent).toContain("Post-hoc");
    const snap = screen.getByTestId("q-snapshot-notice");
    expect(snap.textContent).toContain("Not available");
    expect(snap.textContent).toContain("uv run python -m scripts.admin.snapshot");
    expect(screen.getByTestId("q-failsafe-queue_full").textContent).toContain("1");
    expect(screen.getByText(en["admin.q.queueFullNote"])).toBeTruthy();
    expect(screen.queryByTestId("q-constrained")).toBeNull(); // not invented without a snapshot
  });

  it("service health: icon + text statuses, 4B not probed, version pins, memory alert, stale snapshot", async () => {
    signInAs("admin");
    const { calls } = mockApi({ "GET /api/admin/health": HEALTH });
    renderApp("/staff/admin/health");
    const services = await screen.findByTestId("h-services");
    const rows = within(services).getAllByRole("row").slice(1);
    const byName = Object.fromEntries(rows.map((r) => [r.querySelector("code")!.textContent, badge(r)]));
    expect(byName).toMatchObject({ "clinic-postgres": "up", "clinic-valkey": "down", "clinic-llm": "notProbed", "clinic-guard": "notProbed" });
    for (const r of rows) {
      const b = r.querySelector(".badge")!;
      expect(b.querySelector(".badge__icon")!.textContent).toBeTruthy();
      expect(b.querySelector(".badge__text")!.textContent).toBeTruthy();
    }
    const models = screen.getByTestId("h-models");
    const pins = within(models).getAllByRole("row").slice(1).map(badge);
    expect(pins).toEqual(["up", "unknown", "down"]);
    expect(within(models).getByText(en["admin.h.modelsNote"])).toBeTruthy();
    expect(badge(screen.getByTestId("h-memory-status"))).toBe("alert");
    expect(badge(screen.getByTestId("h-audit-snapshot"))).toBe("stale");
    expect(badge(screen.getByTestId("h-audit-result"))).toBe("intact");
    // One audited GET; nothing else is called from this page.
    expect(calls.filter((c) => c.path !== "/api/auth/me").map((c) => `${c.method} ${c.path}`)).toEqual(["GET /api/admin/health"]);
  });

  it("a failed load shows an error and keeps the page usable", async () => {
    signInAs("admin");
    mockApi({ "GET /api/admin/health": () => json({ detail: "boom" }, 500) });
    renderApp("/staff/admin/health");
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByRole("heading", { level: 1, name: "Service health" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Refresh" })).toBeTruthy();
  });

  it("is not open to other staff roles (no admin request is made)", async () => {
    for (const role of ["front_desk", "nurse", "clinician"] as const) {
      signInAs(role);
      const { calls } = mockApi({ "GET /api/admin/operations": OPERATIONS });
      const { unmount } = renderApp("/staff/admin/operations");
      expect(await screen.findByRole("heading", { level: 1 })).toBeTruthy();
      expect(screen.queryByTestId("ops-today")).toBeNull();
      expect(calls.some((c) => c.path.startsWith("/api/admin/"))).toBe(false);
      unmount();
      vi.unstubAllGlobals();
    }
  });
});

describe("HealthBadge: icon + text, never colour alone (H17-C1)", () => {
  for (const [lang, msgs] of [["en", en], ["ur", ur]] as const) {
    it(`every health kind has an icon and a translated label (${lang})`, () => {
      window.localStorage.setItem("clinic.lang.v1", lang);
      const { container } = render(
        <I18nProvider>
          {(Object.keys(HEALTH_BADGES) as HealthKind[]).map((k) => (
            <HealthBadge key={k} kind={k} />
          ))}
        </I18nProvider>,
      );
      for (const k of Object.keys(HEALTH_BADGES) as HealthKind[]) {
        const el = container.querySelector(`[data-health="${k}"]`)!;
        expect(el.querySelector(".badge__icon")?.textContent?.trim(), k).toBeTruthy();
        expect(el.querySelector(".badge__text")?.textContent, k).toBe(msgs[HEALTH_BADGES[k].label]);
        expect(el.className, k).not.toMatch(/redflag/);
      }
    });
  }
});
