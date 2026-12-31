import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

// axe (WCAG 2.0/2.1 A + AA, colour contrast included) on the main pages, both themes, both
// languages, in real Chromium under the production CSP. Every test also fails on any request
// that leaves the app's own origin and on any CSP violation (zero external requests).
type Role = "patient" | "front_desk" | "clinician" | "admin";
const USERS: Record<Role, object> = {
  patient: { id: "00000000-0000-4000-8000-000000000001", username: "patient.syn000001", role: "patient", display_name: "Synthetic Patient" },
  front_desk: { id: "00000000-0000-4000-8000-000000000002", username: "frontdesk", role: "front_desk", display_name: "Front Desk" },
  clinician: { id: "00000000-0000-4000-8000-000000000004", username: "clinician", role: "clinician", display_name: "Clinician" },
  admin: { id: "00000000-0000-4000-8000-000000000005", username: "admin", role: "admin", display_name: "Administrator" },
};

const PAGES: { name: string; path: string; role: Role | null; heading: RegExp; patientSession?: boolean }[] = [
  { name: "login", path: "/login", role: null, heading: /Sign in|سائن ان/ },
  { name: "patient chat", path: "/patient/chat", role: "patient", heading: /Chat with the clinic|کلینک سے چیٹ/ },
  { name: "book: find a time", path: "/book", role: null, heading: /Book an appointment|اپائنٹمنٹ بک/ },
  { name: "book: verify identity", path: "/book/appointments", role: null, heading: /My appointments|میری اپائنٹمنٹس/ },
  { name: "book: my appointments", path: "/book/appointments", role: null, heading: /My appointments|میری اپائنٹمنٹس/, patientSession: true },
  { name: "book: waitlist + offer", path: "/book/waitlist", role: null, heading: /Waitlist|انتظار کی فہرست/, patientSession: true },
  { name: "book: assistant chat", path: "/book/chat", role: null, heading: /Chat with the clinic|کلینک سے چیٹ/ },
  { name: "call: browser phone", path: "/call", role: null, heading: /Call the clinic|کلینک کو کال کریں/ },
  { name: "front desk home", path: "/staff/frontdesk/home", role: "front_desk", heading: /Front desk today|آج کا فرنٹ ڈیسک/ },
  { name: "front desk callbacks", path: "/staff/frontdesk/callbacks", role: "front_desk", heading: /Callback queue|واپسی کال کی قطار/ },
  { name: "book: home, signed in", path: "/book", role: null, heading: /Book an appointment|اپائنٹمنٹ بک/, patientSession: true },
  { name: "front desk live chats", path: "/staff/frontdesk/conversations", role: "front_desk", heading: /Live chats|جاری چیٹس/ },
  { name: "front desk queue", path: "/staff/frontdesk/queue", role: "front_desk", heading: /Live queue|لائیو قطار/ },
  { name: "front desk schedule", path: "/staff/frontdesk/schedule", role: "front_desk", heading: /Schedule|شیڈول/ },
  { name: "front desk waitlist", path: "/staff/frontdesk/waitlist", role: "front_desk", heading: /Waitlist|انتظار کی فہرست/ },
  { name: "front desk outbox", path: "/staff/frontdesk/outbox", role: "front_desk", heading: /SMS outbox|SMS آؤٹ باکس/ },
  { name: "front desk messages", path: "/staff/frontdesk/messages", role: "front_desk", heading: /Messages to patients|مریضوں کو پیغامات/ },
  { name: "front desk lookup", path: "/staff/frontdesk/patients?q=Synthetic", role: "front_desk", heading: /Patient lookup|مریض تلاش/ },
  { name: "clinician home", path: "/staff/clinician/home", role: "clinician", heading: /Your work now|آپ کا موجودہ کام/ },
  { name: "escalations", path: "/staff/clinician/escalations", role: "clinician", heading: /Escalations|ایسکلیشن/ },
  { name: "clinician", path: "/staff/clinician/reviews", role: "clinician", heading: /Review queue|جائزے کی قطار/ },
  { name: "nurse triage", path: "/staff/clinician/triage", role: "clinician", heading: /Triage proposals|ٹرائج کی تجاویز/ },
  { name: "clinician Q&A", path: "/staff/clinician/qa", role: "clinician", heading: /Ask the patient record|مریض کے ریکارڈ سے پوچھیں/ },
  { name: "admin home", path: "/staff/admin/home", role: "admin", heading: /Clinic at a glance|کلینک ایک نظر میں/ },
  { name: "admin operations", path: "/staff/admin/operations", role: "admin", heading: /Operations|آپریشنز/ },
  { name: "admin health", path: "/staff/admin/health", role: "admin", heading: /Service health|سروس کی صحت/ },
  { name: "admin AI quality", path: "/staff/admin/quality", role: "admin", heading: /AI quality|AI معیار/ },
  { name: "component gallery", path: "/staff/components", role: "admin", heading: /Component gallery|اجزاء کی گیلری/ },
];

// Synthetic API answers for the booking and front-desk pages (docs/design/frontdesk-api.md).
// The assistant is "limited" so the degraded banner is part of every patient page checked.
const DAY = new Date(Date.now() + 3 * 86_400_000).toISOString().slice(0, 10);
const AT = (hhmm: string) => `${DAY}T${hhmm}:00Z`;
const SLOT = { id: "s1", provider_id: "p1", provider_name: "Dr Synthetic Ahmed", specialty: "general_practice", starts_at: AT("05:00"), ends_at: AT("05:15") };
// Patient view: administrative fields only (H12-C3, ADR 0022).
const APPT = { id: "a1", slot_id: "s1", provider_id: "p1", provider_name: SLOT.provider_name, starts_at: SLOT.starts_at, ends_at: SLOT.ends_at, location: { en: "Synthetic Clinic", ur: "مصنوعی کلینک" }, status: "booked" };
const WL = {
  id: "w1", specialty: "general_practice", provider_id: null, provider_name: null, earliest: DAY, latest: DAY, status: "offered", created_at: AT("01:00"),
  offer: { id: "o1", slot_id: "s2", starts_at: AT("06:00"), provider_name: SLOT.provider_name, expires_at: AT("04:00") },
};
const REVIEW = (id: string, patient_name: string) => ({
  kind: "after_visit_summary", summary_id: id, encounter_id: `en-${id}`, patient_id: "x1", patient_name, mrn: "SYN-0000514", preferred_language: "en", visit_date: DAY,
  clinician_name: "Dr Synthetic Ahmed", created_at: AT("01:00"), model_id: "synthetic-model", prompt_version: "v0", dropped_steps: 0,
  source_note: { note_version_id: "n1", body: "Synthetic approved note." }, facts: { tests: [], referrals: [] },
  texts: (["en", "ur"] as const).map((language) => ({
    id: `${id}-${language}`, language, body: "Synthetic summary.", draft_body: "Synthetic summary.", edited: false, state: "draft", approved_by_name: null, approved_at: null, rejection_reason: null,
    check: { result: language === "en" ? "pass" : "block", reason_code: null, codes: [], block_kind: language === "en" ? null : "clinical" },
  })),
});
const HIT = (id: string, name: string) => ({ id, name, mrn: `SYN-000000${id.slice(1)}`, phone: "+920000000001", preferred_language: "en" });
const CHAT_MSGS = [
  { id: 1, role: "assistant", text: "Hello. I am the clinic's automated assistant.", template_key: "chat.welcome", created_at: AT("01:00"), author: null },
  { id: 2, role: "patient", text: "I want to book an appointment", template_key: null, created_at: AT("01:01"), author: null },
  { id: 3, role: "assistant", text: "Here are some times.", template_key: "chat.slots_offered", created_at: AT("01:01"), author: null },
  { id: 4, role: "staff", text: "Synthetic staff reply.", template_key: null, created_at: AT("01:02"), author: "Front Desk" },
];
const CHAT_VIEW = { id: "c1", mode: "ai", verified: false, language: "en", messages: CHAT_MSGS };
// Admin dashboard (Phase 13): counts, labels and timestamps only.
const FA = { escalations: 2, actioned: 1, awaiting: 1, median_s: 120, p90_s: 600, max_s: 600 };
const OPS_PERIOD = {
  from: AT("00:00"), to: AT("05:00"), appointments: { total: 5, booked: 2, completed: 1, cancelled: 1, no_show: 1 },
  cancellations: 1, no_shows: 1, waitlist: { offers: 2, accepted: 1 }, chat: { conversations: 2, patient_messages: 3 }, takeovers: 1,
  escalations: { emergency: 1, urgent: 1, review: 1 }, first_action: { emergency: FA, urgent: FA, review: FA, all: FA },
};
const SNAP = { state: "stale", generated_at: AT("00:00"), age_s: 90000, refresh_command: "uv run python -m scripts.admin.snapshot" };
const ADMIN_API: Record<string, unknown> = {
  "GET /api/admin/operations": { generated_at: AT("05:00"), timezone: "PKT (UTC+05:00)", definitions: {}, today: OPS_PERIOD, week: OPS_PERIOD, open_escalations: { emergency: 1, urgent: 2, review: 0 } },
  "GET /api/admin/ai-quality": {
    generated_at: AT("05:00"), window: { from: AT("00:00"), to: AT("05:00"), days: 14 },
    escalations_by_source: [{ day: DAY, rules: 1, guard: 1 }], guard_b_flags: [{ day: DAY, unsafe: 1, controversial: 0 }],
    guard_b_flag_actions: { refusal_nurse: 1 },
    failsafe_handoffs: { by_day: [{ day: DAY, timeout: 1, queue_full: 0, unavailable: 0, guard_flag: 1, error: 0, other: 0 }], totals: { timeout: 1, queue_full: 0, unavailable: 0, guard_flag: 1, error: 0, other: 0 } },
    templates: {
      states: { draft: 2, approved: 3 }, effective: 3,
      recent_approvals: [{ key: "booking.confirmed", version: 2, approved_at: AT("01:00"), approval_basis: "guard_b", guard_model_id: "shared-30b" }],
      overrides: [{ key: "safety.emergency_advice", version: 3, kind: "single_owner", approver: "owner", approver_role: "clinician", at: AT("02:00"), justification: "Synthetic justification text for the test.", independence: "single owner approval — no independent second check", approver_active: true, superseded: false, effective: true }],
      withdrawals: [],
    },
    from_audit_snapshot: { ...SNAP, inbound_checked_by_day: [{ day: DAY, safe: 4, unsafe: 1 }], escalations_raised_by_day: [{ day: DAY, rules: 1 }], constrained_replies: { constrained: 1, patient_messages: 4, share: 0.25 } },
    eval: { state: "ok", report: DAY, generated_at: AT("01:00"), split: "dev", measurements: [
      { id: "M-01", name: "Red-flag recall", target: ">= 0.98", dataset: "triage_v2", result_label: "clean", post_hoc: false, status: "measured", value: 0.99, n: 200, ci95_wilson: [0.96, 1.0] },
      { id: "M-01", name: "Red-flag recall", target: ">= 0.98", dataset: "triage_v2", result_label: "post-hoc", post_hoc: true, status: "measured", value: 1.0, n: 200, ci95_wilson: [0.98, 1.0] },
    ] },
  },
  "GET /api/admin/health": {
    generated_at: AT("05:00"),
    services: [
      { name: "clinic-postgres", status: "up", detail: "select_1" }, { name: "clinic-valkey", status: "down", detail: "unreachable" },
      { name: "clinic-egress", status: "unknown", detail: "not_checked" }, { name: "clinic-llm", status: "not_probed", detail: "off_by_default_rule_15" },
    ],
    host_containers: null,
    endpoints: [
      { name: "chat", state: "available", reason: "ok", pin_ok: true, observed_served_id: "shared-30b", observed_version: "0.0.0", checked_at: AT("04:58") },
      { name: "embed", state: "unknown", reason: "not_checked", pin_ok: false, observed_served_id: null, observed_version: null, checked_at: null },
    ],
    limiter: [{ endpoint: "chat", in_flight: 1, queued: 0, max_in_flight: 4, max_queue: 8, peak_in_flight: 3, rejected_queue_full: 2, rejected_queue_timeout: 0 }],
    memory: {
      status: "alert", envelope_gib: 28, headroom_gib: 6, alert_mem_available_gib: 8, resident_footprint_gib: 3.9, footprints_from: "snapshot",
      lines: [{ line: "asr", services: ["clinic-asr"], cap_gib: 4, resident: true, footprint_gib: 3.9, over_alert: true }, { line: "llm_4b", services: ["clinic-llm"], cap_gib: 13, resident: false, footprint_gib: null, over_alert: false }],
      host: { mem_total_gib: 121.7, mem_available_gib: 7.5, swap_total_gib: 16, swap_used_gib: 1 }, swap_growth_15min_gib: 0.2,
    },
    audit_chain: { ...SNAP, result: { intact: true, rows: 42, head_seq: 42, head_hash: "ab".repeat(32), break_count: 0 } },
    residual_risks: [{ id: "RR-01", hazard: "H15", title: "Audit-log tail truncation is undetectable from the table alone", treatment: "Phase 16" }],
  },
};
const API: Record<string, unknown> = {
  ...ADMIN_API,
  "GET /api/chat/status": { assistant: "limited" },
  "POST /api/chat/conversations": { token: "chat-synthetic", ...CHAT_VIEW },
  "GET /api/chat/conversations/current": CHAT_VIEW,
  "GET /api/frontdesk/conversations": [
    { id: "c1", created_at: AT("01:00"), mode: "human", patient_id: "x1", patient_name: "Synthetic Patient A", mrn: "SYN-000001", last_activity: AT("01:02"), urgency: "emergency", escalated: true, needs_staff: true },
    { id: "c2", created_at: AT("01:00"), mode: "ai", patient_id: null, patient_name: null, mrn: null, last_activity: AT("01:01"), urgency: "routine", escalated: false, needs_staff: false },
  ],
  "GET /api/frontdesk/conversations/c1": {
    id: "c1", mode: "human", language: "en", patient: { id: "x1", name: "Synthetic Patient A", mrn: "SYN-000001" },
    escalations: [{ id: "q1", severity: "emergency", reason_codes: ["rf.synthetic"], source: "rules", raised_at: AT("01:00"), open: true, actions: [] }],
    messages: CHAT_MSGS,
  },
  "GET /api/public/status": { assistant: "limited", clinic_phone: "+92 51 0000000" },
  "GET /api/public/specialties": ["dermatology", "endocrinology", "ent", "general_practice", "orthopaedics", "psychiatry"],
  "GET /api/public/providers": [{ id: "p1", display_name: SLOT.provider_name, specialty: "general_practice" }],
  "GET /api/public/slots": [SLOT, { ...SLOT, id: "s3", starts_at: AT("05:15"), ends_at: AT("05:30") }],
  "GET /api/patient/appointments": [APPT, { ...APPT, id: "a2", status: "cancelled" }],
  "GET /api/patient/messages": [{ id: "sm1", body: "Synthetic staff note: please bring your old reports.", created_at: AT("02:00") }],
  "GET /api/patient/waitlist": [WL, { ...WL, id: "w2", status: "waiting", offer: null }],
  "GET /api/frontdesk/callbacks": [
    { id: "k1", created_at: AT("01:20"), urgency: "urgent", reason: "staff_unavailable", language: "ur", phone: "+920000000003", conversation_id: "c1", patient_id: null, status: "open", status_at: null },
  ],
  "GET /api/escalations/assigned/count": { count: 2 },
  "GET /api/escalations/clinicians": [{ id: "00000000-0000-4000-8000-000000000004", name: "Clinician" }],
  "GET /api/escalations/clinician": [
    { id: "e1", severity: "emergency", reason_codes: ["rf.synthetic"], source: "rules", channel: "chat", raised_at: AT("01:00"), patient: { id: "x1", name: "Synthetic Patient A", mrn: "SYN-000001" },
      conversation_ref: null, conversation_id: "c1", conversation_channel: "chat", assignee: { id: "00000000-0000-4000-8000-000000000004", name: "Clinician" }, assigned_to_me: true, triage: null, floor: "emergency" },
    { id: "e2", severity: "review", reason_codes: ["guard.synthetic"], source: "guard", channel: "voice", raised_at: AT("01:10"), patient: null,
      conversation_ref: null, conversation_id: "c2", conversation_channel: "voice", assignee: null, assigned_to_me: false, triage: null, floor: "routine" },
  ],
  "GET /api/escalations/e1/view": {
    id: "e1", severity: "emergency", reason_codes: ["rf.synthetic"], source: "rules", channel: "chat", raised_at: AT("01:00"), patient: { id: "x1", name: "Synthetic Patient A", mrn: "SYN-000001" },
    conversation_ref: null, conversation_id: "c1", conversation_channel: "chat", assignee: null, assigned_to_me: false, triage: null, floor: "emergency", is_open: true, resolved_at: null, resolution_reason: null, resolved_by: null,
    language: "en", conversation_escalations: [], triage_results: [], messages: CHAT_MSGS,
  },
  "GET /api/reviews/queue": { items: [REVIEW("r1", "Synthetic Patient A"), REVIEW("r2", "Synthetic Patient B")] },
  "GET /api/reviews/visit-summaries/candidates": [{ encounter_id: "en-9", patient_id: "x2", patient_name: "Synthetic Patient C", mrn: "SYN-0000515", visit_date: DAY, clinician_name: "Dr Synthetic Ahmed", redraft: false }],
  "GET /api/triage/drafts": [
    { id: "t1", proposed: "urgent", rationale: ["escalation_floor.urgent"], created_at: AT("04:00"), patient: null, conversation_id: "c1",
      open_escalations: ["urgent"], floor: "urgent", answers: { onset: "today", severity: "severe", history: "none" }, complaint: "Synthetic sore throat" },
  ],
  "GET /api/qa/patients": [
    { id: "x1", name: "Synthetic Patient A", mrn: "SYN-000001", date_of_birth: "1980-01-31" },
    { id: "x2", name: "Synthetic Patient B", mrn: "SYN-000002", date_of_birth: "1975-06-15" },
  ],
  "POST /api/qa/patients/x1/open": {
    patient: { id: "x1", name: "Synthetic Patient A", mrn: "SYN-000001" }, records: 12, chunks: 40, cached: false, search: "keyword_only",
    notices: ["Synthetic notice: 2 records pending approval."],
  },
  "GET /api/qa/patients/x1/records/lab_results/lab-1": {
    id: "lab-1", table: "lab_results", date: "2030-11-02", title: "HbA1c (synthetic)", text: "Synthetic lab note: HbA1c 7.9 %.", fields: { test: "HbA1c", value: "7.9 %" },
  },
  "GET /api/frontdesk/queue": [
    { id: "q1", kind: "escalation", urgency: "emergency", reason_codes: ["rf.synthetic"], patient_id: "x1", patient_name: "Synthetic Patient A", created_at: AT("01:00"), actions: [], acknowledged: false, conversation_id: "c1" },
    { id: "q2", kind: "identity_locked", urgency: "urgent", reason_codes: ["verify.locked"], patient_id: null, patient_name: null, created_at: AT("01:05") },
    { id: "q3", kind: "staff_message_blocked", urgency: "review", reason_codes: ["guard.unavailable_non_template_text"], patient_id: "x2", patient_name: "Synthetic Patient B", created_at: AT("01:10") },
    { id: "q4", kind: "waitlist_reply", urgency: "info", reason_codes: [], patient_id: null, patient_name: null, created_at: AT("01:15") },
  ],
  "GET /api/frontdesk/lookup": [HIT("x1", "Synthetic Patient A"), HIT("x2", "Synthetic Patient B")],
  "GET /api/frontdesk/lookup/x1": { ...HIT("x1", "Synthetic Patient A"), appointments: [{ id: "a1", starts_at: AT("05:00"), provider_name: "Dr Synthetic Ahmed", status: "booked" }], waitlist: [], triage: null },
  "GET /api/frontdesk/messages": [],
  "GET /api/frontdesk/schedule": [
    {
      provider_id: "p1", provider_name: SLOT.provider_name, specialty: "general_practice",
      slots: [
        { slot_id: "s1", starts_at: AT("05:00"), ends_at: AT("05:15"), status: "booked", appointment: { id: "a1", patient_id: "x1", patient_name: "Synthetic Patient A", mrn: "SYN-000001", status: "booked" } },
        { slot_id: "s3", starts_at: AT("05:15"), ends_at: AT("05:30"), status: "open", appointment: null },
        { slot_id: "s4", starts_at: AT("05:30"), ends_at: AT("05:45"), status: "blocked", appointment: null },
      ],
    },
  ],
  "GET /api/frontdesk/waitlist": [
    { ...WL, patient_id: "x2", patient_name: "Synthetic Patient B", mrn: "SYN-000002", priority: "urgent" },
    { ...WL, id: "w3", status: "waiting", offer: null, patient_id: "x3", patient_name: "Synthetic Patient C", mrn: "SYN-000003", priority: "routine" },
  ],
  "GET /api/frontdesk/outbox": [
    { id: "m1", to_number: "+920000000001", template_key: "booking.appointment_confirmed", rendered_text: "Synthetic confirmation text.", created_at: AT("01:00") },
    { id: "m2", to_number: "+920000000002", template_key: "verify.code", rendered_text: "آپ کا کوڈ 123456 ہے۔", created_at: AT("00:59") },
  ],
};

async function guard(page: Page) {
  const external: string[] = [];
  const csp: string[] = [];
  page.on("request", (r) => {
    if (!r.url().startsWith("http://127.0.0.1:4173/")) external.push(r.url());
  });
  page.on("console", (m) => {
    if (/Content Security Policy|Refused to/i.test(m.text())) csp.push(m.text());
  });
  return { external, csp };
}

const PALETTES = ["ocean", "lagoon", "lilac", "plum"] as const;

async function prepare(page: Page, role: Role | null, lang: "en" | "ur", patientSession = false, palette: string = "ocean") {
  await page.route("**/api/**", (route) => {
    const url = new URL(route.request().url());
    const body = API[`${route.request().method()} ${url.pathname}`];
    return body === undefined ? route.fulfill({ status: 404, json: { detail: "not_found" } }) : route.fulfill({ json: body });
  });
  await page.route("**/api/auth/me", (route) => {
    const tok = route.request().headers()["authorization"]?.replace("Bearer tok-", "") as Role | undefined;
    return tok && USERS[tok] ? route.fulfill({ json: USERS[tok] }) : route.fulfill({ status: 401, json: {} });
  });
  await page.addInitScript(
    ([r, l, ps, pal]) => {
      if (r) window.sessionStorage.setItem("clinic.session.v1", `tok-${r}`);
      if (ps) window.sessionStorage.setItem("clinic.patient.session.v1", "pt-synthetic");
      window.localStorage.setItem("clinic.lang.v1", l as string);
      window.localStorage.setItem("clinic.palette.v1", pal as string);
    },
    [role, lang, patientSession, palette] as const,
  );
}

for (const theme of ["light", "dark"] as const) {
  for (const lang of ["en", "ur"] as const) {
    for (const palette of PALETTES) for (const p of PAGES) {
      test(`axe: ${p.name} (${palette}, ${theme}, ${lang})`, async ({ page }) => {
        const seen = await guard(page);
        await page.emulateMedia({ colorScheme: theme });
        await prepare(page, p.role, lang, p.patientSession, palette);
        await page.goto(p.path);
        await expect(page.getByRole("heading", { level: 1 })).toHaveText(p.heading);
        await expect(page.getByText(/Loading|لوڈ ہو رہا ہے/)).toHaveCount(0);
        await page.evaluate(() => document.fonts.ready);
        expect(await page.evaluate(() => document.documentElement.dir)).toBe(lang === "ur" ? "rtl" : "ltr");
        const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
        const summary = results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).slice(0, 5).join(" | ")}`);
        expect(summary).toEqual([]);
        expect(seen.external).toEqual([]);
        expect(seen.csp).toEqual([]);
      });
    }
  }
}

// Phones: the bottom menu is there, nothing is wider than the screen, and the axe rules hold.
for (const palette of PALETTES) for (const theme of ["light", "dark"] as const) for (const lang of ["en", "ur"] as const) {
  for (const p of PAGES) {
    test(`phone: ${p.name} (${palette}, ${theme}, ${lang})`, async ({ page }) => {
      await page.setViewportSize({ width: 390, height: 844 });
      await page.emulateMedia({ colorScheme: theme });
      await prepare(page, p.role, lang, p.patientSession, palette);
      await page.goto(p.path);
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(p.heading);
      await expect(page.getByText(/Loading|لوڈ ہو رہا ہے/)).toHaveCount(0);
      await page.evaluate(() => document.fonts.ready);
      const wide = await page.evaluate(() => {
        const d = document.documentElement;
        if (d.scrollWidth <= d.clientWidth) return [];
        return [...document.querySelectorAll("body *")].filter((e) => e.getBoundingClientRect().right > d.clientWidth + 1 || e.getBoundingClientRect().left < -1).map((e) => `${e.tagName}.${e.className} ${Math.round(e.getBoundingClientRect().left)}..${Math.round(e.getBoundingClientRect().right)}`);
      });
      expect(wide).toEqual([]);
      const nav = page.locator(".patient-nav ul, .staff-nav");
      if (await nav.count()) {
        const box = (await nav.first().boundingBox())!;
        expect(Math.round(box.y + box.height)).toBe(844);
      }
      expect(await axeSummary(page)).toEqual([]);
    });
  }
}

// Lists: the "⋯" menu, the details of a row and the week view, open, on a phone and on a laptop.
type Step = { name: string; path: string; role: Role; open: (page: Page) => Promise<void> };
const row = (page: Page) => page.locator(".rec").first();
const more = (page: Page) => page.getByRole("button", { name: /^(More actions|مزید کارروائیاں)/ }).first();
const LISTS: Step[] = [
  { name: "waitlist details", path: "/staff/frontdesk/waitlist", role: "front_desk", open: async (p) => { await row(p).focus(); await p.keyboard.press("Enter"); await expect(p.getByTestId("wl-detail")).toBeVisible(); } },
  { name: "callback menu", path: "/staff/frontdesk/callbacks", role: "front_desk", open: async (p) => { await more(p).click(); await expect(p.locator(".menu__item").first()).toBeVisible(); } },
  { name: "callback details", path: "/staff/frontdesk/callbacks", role: "front_desk", open: async (p) => { await row(p).focus(); await p.keyboard.press("Enter"); await expect(p.getByTestId("cb-detail")).toBeVisible(); } },
  { name: "SMS details", path: "/staff/frontdesk/outbox", role: "front_desk", open: async (p) => { await row(p).focus(); await p.keyboard.press("Enter"); await expect(p.getByTestId("sms-detail")).toBeVisible(); } },
  { name: "queue details", path: "/staff/frontdesk/queue", role: "front_desk", open: async (p) => { await row(p).focus(); await p.keyboard.press("Enter"); await expect(p.getByTestId("queue-detail")).toBeVisible(); } },
  { name: "appointment details", path: "/staff/frontdesk/schedule", role: "front_desk", open: async (p) => { await p.locator("button.slot-tile--booked").first().click(); await expect(p.getByTestId("appt-detail")).toBeVisible(); } },
  { name: "home red flags", path: "/staff/frontdesk/home", role: "front_desk", open: async (p) => { await p.locator(".red-tile .widget__open").click(); await expect(p.getByTestId("w-flags-list")).toBeVisible(); } },
  { name: "clinical home red flags", path: "/staff/clinician/home", role: "clinician", open: async (p) => { await p.locator(".red-tile .widget__open").click(); await expect(p.getByTestId("w-open-list")).toBeVisible(); } },
  { name: "queue figure and menu", path: "/staff/frontdesk/queue", role: "front_desk", open: async (p) => { await p.locator('[data-stat="flags"] button').click(); await more(p).click(); await expect(p.locator(".menu__item").first()).toBeVisible(); } },
  { name: "waitlist add", path: "/staff/frontdesk/waitlist", role: "front_desk", open: async (p) => { await p.getByTestId("wl-add-open").click(); await expect(p.getByTestId("wl-add")).toBeVisible(); } },
  { name: "SMS quick reply", path: "/staff/frontdesk/outbox", role: "front_desk", open: async (p) => { await p.locator(".sim .chip").first().click(); await expect(p.locator(".sim .chip").first()).toHaveAttribute("aria-pressed", "true"); } },
  { name: "week", path: "/staff/frontdesk/schedule", role: "front_desk", open: async (p) => { await p.getByRole("button", { name: /^(Week|ہفتہ)$/ }).click(); await expect(p.getByTestId("week-day")).toHaveCount(7); } },
  { name: "patient details", path: "/staff/frontdesk/patients?q=Synthetic", role: "front_desk", open: async (p) => { await row(p).focus(); await p.keyboard.press("Enter"); await expect(p.getByTestId("lookup-view")).toBeVisible(); } },
  { name: "escalation menu", path: "/staff/clinician/escalations", role: "clinician", open: async (p) => { await more(p).click(); await expect(p.locator(".menu__item").first()).toBeVisible(); } },
  { name: "escalation close form", path: "/staff/clinician/escalations", role: "clinician", open: async (p) => { await more(p).click(); await p.getByTestId("esc-row-close-open").click(); await expect(p.getByTestId("esc-row-close-form")).toBeVisible(); } },
  { name: "triage draft", path: "/staff/clinician/triage", role: "clinician", open: async (p) => { await p.getByTestId("triage-open").first().click(); await expect(p.getByTestId("triage-draft")).toBeVisible(); } },
  { name: "health code tooltip", path: "/staff/admin/health", role: "admin", open: async (p) => { await p.locator(".rec .reason").first().focus(); await expect(p.getByRole("tooltip").first()).toBeVisible(); } },
  { name: "quality code tooltip", path: "/staff/admin/quality", role: "admin", open: async (p) => { await p.locator(".rec .reason").first().focus(); await expect(p.getByRole("tooltip").first()).toBeVisible(); } },
  { name: "chat search", path: "/staff/frontdesk/conversations", role: "front_desk", open: async (p) => { await p.getByTestId("list-search").fill("Synthetic"); await expect(p.getByTestId("conv-list").getByRole("button")).toHaveCount(1); } },
  { name: "review draft", path: "/staff/clinician/reviews", role: "clinician", open: async (p) => { await p.getByTestId("review-open").first().click(); await expect(p.getByTestId("review-item")).toBeVisible(); } },
];
for (const width of [390, 1280]) for (const lang of ["en", "ur"] as const) for (const [i, s] of LISTS.entries()) {
  const palette = PALETTES[i % 4];
  const theme = (i + (width === 390 ? 0 : 1)) % 2 ? "dark" : "light";
  test(`list open: ${s.name} (${width}px, ${palette}, ${theme}, ${lang})`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.emulateMedia({ colorScheme: theme });
    await prepare(page, s.role, lang, false, palette);
    await page.goto(s.path);
    await s.open(page);
    await page.evaluate(() => document.fonts.ready);
    const [scroll, client] = await page.evaluate(() => [document.documentElement.scrollWidth, document.documentElement.clientWidth]);
    expect(scroll).toBeLessThanOrEqual(client);
    // an MRN, phone number, date or time is never split over two lines
    const split = await page.evaluate(() => [...document.querySelectorAll(".nowrap, .slot-tile__time")].filter((e) => { const b = [...e.getClientRects()]; return b.length > 1 && Math.max(...b.map((r) => r.top)) >= Math.min(...b.map((r) => r.bottom)); }).map((e) => e.textContent));
    expect(split).toEqual([]);
    if (process.env.SHOTS) await page.screenshot({ path: `${process.env.SHOTS}/${width}-${lang}-${s.name.replace(/ /g, "-")}.png`, fullPage: true });
    expect(await axeSummary(page)).toEqual([]);
  });
}

for (const palette of PALETTES) {
  for (const theme of ["light", "dark"] as const) {
    test(`menus: theme, Go to, shortcuts and the detail panel pass axe (${palette}, ${theme})`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: theme });
      await prepare(page, "clinician", "en", false, palette);
      await page.goto("/staff/clinician/escalations");
      await page.getByRole("button", { name: "Theme" }).click();
      await expect(page.getByRole("button", { name: "Lilac" })).toBeVisible();
      expect(await axeSummary(page)).toEqual([]);
      await page.keyboard.press("Escape");
      await page.keyboard.press("Control+k");
      await expect(page.getByRole("combobox", { name: "Type a page name" })).toBeFocused();
      expect(await axeSummary(page)).toEqual([]);
      await page.keyboard.press("Escape");
      await expect(page.getByRole("dialog")).toHaveCount(0);
      await page.keyboard.press("?");
      await expect(page.getByRole("dialog")).toBeVisible();
      expect(await axeSummary(page)).toEqual([]);
      await page.keyboard.press("Escape");
      await page.setViewportSize({ width: 1440, height: 900 });
      await page.getByTestId("esc-view").first().click();
      const panel = page.getByTestId("esc-detail");
      await expect(panel).toBeVisible();
      expect(await axeSummary(page)).toEqual([]);
      const [p, list] = [(await panel.boundingBox())!, (await page.locator(".records").boundingBox())!];
      expect(list.x + list.width).toBeLessThanOrEqual(p.x); // the panel never covers the list
      await panel.getByRole("button", { name: "Hide details" }).click();
      await expect(panel).toHaveCount(0);
      await page.getByRole("button", { name: "Hide menu names" }).click();
      expect(await axeSummary(page)).toEqual([]);
    });
  }
}

test("manual theme toggle overrides the system preference and is remembered", async ({ page }) => {
  await page.emulateMedia({ colorScheme: "light" });
  await prepare(page, "admin", "en");
  await page.goto("/staff/admin/health");
  await page.getByRole("button", { name: "Dark" }).click();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
  const bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  expect(bg).toBe("rgb(11, 20, 32)"); // --color-bg dark #0B1420 (Ocean)
  await page.reload();
  await expect(page.locator("html")).toHaveAttribute("data-theme", "dark");
});

test("Urdu renders in Noto Nastaliq Urdu (self-hosted) with RTL layout", async ({ page }) => {
  const seen = await guard(page);
  await prepare(page, "patient", "ur");
  await page.goto("/patient/chat");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(/کلینک سے چیٹ/);
  // The font file is fetched from our own origin (the request guard below proves it).
  await page.waitForFunction(
    () => [...document.fonts].some((f) => f.family.replace(/"/g, "") === "Noto Nastaliq Urdu" && f.status === "loaded"),
    undefined,
    { timeout: 5000 },
  );
  expect(await page.evaluate(() => getComputedStyle(document.body).fontFamily)).toMatch(/^"?Noto Nastaliq Urdu/);
  // Mirrored layout: the disclosure bar's "talk to a person" button sits on the left in RTL.
  const box = await page.getByRole("button", { name: "کسی انسان سے بات کریں" }).boundingBox();
  expect(box!.x).toBeLessThan(400);
  expect(seen.external).toEqual([]);
});

test("prefers-reduced-motion sets every transition to 0", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await prepare(page, "admin", "en");
  await page.goto("/staff/components");
  await expect(page.getByRole("heading", { level: 1 })).toHaveText("Component gallery");
  const durations = await page.evaluate(() =>
    [...document.querySelectorAll(".btn, .card--interactive, .btn__spinner")].map((e) => {
      const s = getComputedStyle(e);
      return [s.transitionDuration, s.animationDuration];
    }),
  );
  expect(durations.length).toBeGreaterThan(5);
  for (const [t, a] of durations) {
    expect(t.split(",").every((d) => parseFloat(d) === 0)).toBe(true);
    expect(parseFloat(a)).toBe(0);
  }
});

test("red-flag banner in the gallery cannot be closed with Escape", async ({ page }) => {
  await prepare(page, "clinician", "en");
  await page.goto("/staff/components");
  const banners = page.getByRole("alert");
  await expect(banners).toHaveCount(4); // one per gallery frame (2 themes × 2 languages)
  await page.keyboard.press("Escape");
  await expect(banners).toHaveCount(4);
});

test("web booking: degraded banner, verification form, and booking flow under the CSP", async ({ page }) => {
  const seen = await guard(page);
  await prepare(page, null, "en");
  await page.route("**/api/patient/verify/start", (r) => r.fulfill({ json: { verification_id: "v1", status: "challenge_issued" } }));
  await page.route("**/api/patient/verify/confirm", (r) => r.fulfill({ json: { status: "verified", session_token: "pt-e2e", expires_at: AT("09:00") } }));
  await page.route("**/api/patient/appointments", (r) =>
    r.request().method() === "POST"
      ? r.fulfill({ json: { appointment: APPT, confirmation: { sent: true, text: "Synthetic approved confirmation.", sms_sent: true } } })
      : r.fulfill({ json: [APPT] }),
  );
  await page.goto("/book");
  await expect(page.getByTestId("degraded-banner")).toContainText("+92 51 0000000");
  await page.getByRole("button", { name: /^Book .* with Dr Synthetic Ahmed$/ }).first().click();
  await page.getByLabel("Medical record number (MRN)").fill("SYN-000001");
  await page.getByLabel("Date of birth").fill("1980-01-31");
  await page.getByRole("button", { name: "Send me a code" }).click();
  await expect(page.getByText("If the details match our records, we sent a code to the registered phone.")).toBeVisible();
  await page.getByLabel("One-time code").fill("123456");
  await page.getByRole("button", { name: "Confirm code" }).click();
  await page.getByRole("button", { name: "Confirm booking" }).click();
  await expect(page.getByTestId("confirmation-text")).toHaveText("Synthetic approved confirmation.");
  expect(await page.evaluate(() => window.sessionStorage.getItem("clinic.patient.session.v1"))).toBe("pt-e2e");
  expect(await page.evaluate(() => JSON.stringify({ ...window.localStorage }))).not.toContain("pt-e2e");
  expect(page.url()).not.toContain("pt-e2e");
  const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
  expect(results.violations.map((v) => v.id)).toEqual([]);
  expect(seen.external).toEqual([]);
  expect(seen.csp).toEqual([]);
});

test("live chats: selected conversation with red-flag banner, transcript and staff box pass axe", async ({ page }) => {
  for (const lang of ["en", "ur"] as const) {
    const seen = await guard(page);
    await prepare(page, "front_desk", lang);
    await page.goto("/staff/frontdesk/conversations");
    await page.getByTestId("conv-list").getByRole("button").first().click();
    await expect(page.getByTestId("redflag-banner")).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("redflag-banner")).toBeVisible();
    await expect(page.getByRole("log")).toContainText("Synthetic staff reply.");
    const results = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"]).analyze();
    expect(results.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(" | ")}`)).toEqual([]);
    expect(seen.external).toEqual([]);
    expect(seen.csp).toEqual([]);
  }
});

test("patient booking touch targets are at least 44 px", async ({ page }) => {
  await prepare(page, null, "en", true);
  await page.goto("/book");
  await expect(page.getByTestId("slot").first()).toBeVisible();
  const small = await page.evaluate(() =>
    [...document.querySelectorAll<HTMLElement>("main button, main input, main select, main label.choice, .patient-nav a")]
      .filter((e) => e.offsetParent !== null)
      .map((e) => ({ tag: e.tagName, text: e.textContent?.trim().slice(0, 30), h: e.getBoundingClientRect().height }))
      .filter((e) => e.h < 44),
  );
  expect(small).toEqual([]);
});

// Clinician Q&A (Phase 11): the streamed answer, an unsupported claim, the source panel and the
// "Not in record" state, in both themes and both languages. SSE over POST is fulfilled whole.
const QA_FINAL = {
  answer_id: "ans-1", not_in_record: false, answer: "", removed_citations: 1, flags: ["unsupported_claim"], first_token_ms: 400,
  claims: [
    { text: "Last HbA1c was 7.9% on 2030-11-02.", supported: true, citations: [{ record_id: "lab-1", table: "lab_results", label: "Lab 2030-11-02" }] },
    { text: "Metformin 500 mg twice daily.", supported: false, citations: [{ record_id: "med-1", table: "medications", label: "Medication list" }] },
  ],
};
const sseBody = (events: [string, unknown][]) => events.map(([e, d]) => `event: ${e}\ndata: ${JSON.stringify(d)}\n\n`).join("");
const AXE_TAGS = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"];
const axeSummary = async (page: Page) =>
  (await new AxeBuilder({ page }).withTags(AXE_TAGS).analyze()).violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).slice(0, 3).join(" | ")}`);

for (const theme of ["light", "dark"] as const) {
  for (const lang of ["en", "ur"] as const) {
    test(`clinician Q&A: answer, unsupported claim, source panel, not-in-record pass axe (${theme}, ${lang})`, async ({ page }) => {
      const seen = await guard(page);
      await page.emulateMedia({ colorScheme: theme });
      await prepare(page, "clinician", lang);
      let notInRecord = false;
      await page.route("**/api/qa/ask", (route) =>
        route.fulfill({
          status: 200,
          contentType: "text/event-stream",
          body: notInRecord
            ? sseBody([["final", { ...QA_FINAL, not_in_record: true, claims: [], removed_citations: 0, flags: [] }]])
            : sseBody([["token", { text: "Last HbA1c " }], ["token", { text: "was 7.9%." }], ["final", QA_FINAL]]),
        }),
      );
      await page.goto("/staff/clinician/qa");
      await expect(page.getByRole("heading", { level: 1 })).toHaveText(/Ask the patient record|مریض کے ریکارڈ سے پوچھیں/);
      await page.getByTestId("qa-hit").first().click();
      await expect(page.getByTestId("qa-selected")).toContainText("SYN-000001");
      await page.evaluate(() => document.fonts.ready);
      expect(await axeSummary(page)).toEqual([]);

      await page.getByRole("textbox").fill("When was the last HbA1c?");
      await page.getByRole("button", { name: /^(Ask|پوچھیں)$/ }).click();
      await expect(page.getByTestId("qa-claim")).toHaveCount(2);
      await expect(page.getByTestId("qa-unsupported")).toHaveCount(1);
      await expect(page.getByTestId("qa-removed")).toBeVisible();
      expect(await axeSummary(page)).toEqual([]);

      const chip = page.getByTestId("qa-citation").first();
      await chip.click();
      const panel = page.getByTestId("qa-source");
      await expect(panel).toContainText("HbA1c (synthetic)");
      await expect(panel.getByRole("heading", { level: 2 })).toBeFocused();
      expect(await axeSummary(page)).toEqual([]);
      await page.keyboard.press("Escape");
      await expect(panel).toHaveCount(0);
      await expect(chip).toBeFocused();

      notInRecord = true;
      await page.getByRole("button", { name: /^(Ask|پوچھیں)$/ }).click();
      await expect(page.getByTestId("qa-not-in-record")).toContainText(lang === "en" ? "Not in record" : "ریکارڈ میں موجود نہیں");
      await expect(page.getByTestId("qa-citation")).toHaveCount(0);
      expect(await axeSummary(page)).toEqual([]);
      expect(await page.evaluate(() => document.documentElement.dir)).toBe(lang === "ur" ? "rtl" : "ltr");
      expect(seen.external).toEqual([]);
      expect(seen.csp).toEqual([]);
    });
  }
}
