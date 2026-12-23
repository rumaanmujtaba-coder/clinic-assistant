import { apiJson } from "./http";

// Admin dashboard (Phase 13, ADR 0028). Admin role only; read-only; every view is
// audited server-side as `admin.view`. Responses carry counts, ids, labels and timestamps only.
type Tok = string | null;

export interface FirstAction {
  escalations: number;
  actioned: number;
  awaiting: number;
  median_s: number | null;
  p90_s: number | null;
  max_s: number | null;
}
export interface OpsPeriod {
  from: string;
  to: string;
  appointments: { total: number; booked: number; completed: number; cancelled: number; no_show: number };
  cancellations: number;
  no_shows: number;
  waitlist: { offers: number; accepted: number };
  chat: { conversations: number; patient_messages: number };
  takeovers: number;
  escalations: Record<string, number>;
  first_action: Record<string, FirstAction>;
}
export interface Operations {
  generated_at: string;
  timezone: string;
  today: OpsPeriod;
  week: OpsPeriod;
  open_escalations: Record<string, number>;
}

export type DayCounts = { day: string } & Record<string, number | string>;
export interface SnapshotInfo {
  state: "missing" | "invalid" | "stale" | "fresh";
  generated_at?: string | null;
  age_s?: number | null;
  refresh_command: string;
}
export interface EvalRow {
  id: string | null;
  name: string | null;
  target: string | null;
  dataset: string | null;
  result_label: string | null;
  post_hoc: boolean;
  status: string | null;
  value: number | null;
  n: number | null;
  ci95_wilson: [number, number] | null;
}
export interface EvalHeadline {
  state: "missing" | "invalid" | "ok";
  report?: string;
  generated_at?: string | null;
  split?: string | null;
  measurements?: EvalRow[];
}
export interface TemplateApproval {
  key: string;
  version: number;
  approved_at: string | null;
  approval_basis: string | null;
  guard_model_id: string | null;
}
export interface TemplateOverride {
  key: string;
  version: number;
  kind: string;
  approver: string;
  approver_role: string;
  at: string;
  justification: string;
  independence: string | null;
  approver_active: boolean;
  superseded: boolean;
  effective: boolean;
}
export interface TemplateWithdrawal {
  key: string;
  version: number;
  by: string;
  by_role: string;
  at: string;
  reason: string;
}
export interface AiQuality {
  generated_at: string;
  window: { from: string; to: string; days: number };
  escalations_by_source: DayCounts[];
  guard_b_flags: { day: string; unsafe: number; controversial: number }[];
  guard_b_flag_actions: Record<string, number>;
  failsafe_handoffs: { by_day: DayCounts[]; totals: Record<string, number> };
  templates: {
    states: Record<string, number>;
    effective: number;
    recent_approvals: TemplateApproval[];
    overrides: TemplateOverride[];
    withdrawals: TemplateWithdrawal[];
  };
  from_audit_snapshot: SnapshotInfo & {
    inbound_checked_by_day: DayCounts[] | null;
    escalations_raised_by_day: DayCounts[] | null;
    constrained_replies: { constrained: number; patient_messages: number; share: number | null } | null;
  };
  eval: EvalHeadline;
}

export type ServiceStatus = "up" | "down" | "not_probed" | "unknown";
export interface ServiceRow {
  name: string;
  status: ServiceStatus;
  detail: string;
}
export interface EndpointRow {
  name: string;
  state: string;
  reason: string;
  pin_ok: boolean;
  endpoint?: string | null;
  observed_served_id?: string | null;
  observed_version?: string | null;
  checked_at?: string | null;
  age_s?: number | null;
  stale?: boolean;
}
export interface LimiterRow {
  endpoint: string;
  in_flight: number;
  queued: number;
  max_in_flight: number;
  max_queue: number;
  peak_in_flight: number;
  rejected_queue_full: number;
  rejected_queue_timeout: number;
}
export interface BudgetLine {
  line: string;
  services: string[];
  cap_gib: number;
  resident: boolean;
  footprint_gib: number | null;
  over_alert: boolean;
}
export interface Health {
  generated_at: string;
  services: ServiceRow[];
  host_containers: Record<string, { state: string; health: string | null }> | null;
  endpoints: EndpointRow[];
  limiter: LimiterRow[];
  memory: {
    status: "ok" | "alert" | "unknown";
    envelope_gib: number;
    headroom_gib: number;
    alert_mem_available_gib: number;
    lines: BudgetLine[];
    resident_footprint_gib: number | null;
    footprints_from: string | null;
    host: { mem_total_gib: number; mem_available_gib: number; swap_total_gib: number; swap_used_gib: number } | null;
    swap_growth_15min_gib: number | null;
  };
  audit_chain: SnapshotInfo & {
    result: { intact: boolean; rows: number; head_seq: number | null; head_hash?: string | null; break_count?: number } | null;
  };
  residual_risks: { id: string; hazard: string; title: string; treatment: string }[];
  /** A-5: configuration patients would notice (e.g. the clinic phone is still the placeholder). */
  config_warnings?: { code: "clinic_phone_placeholder" | "safety_config_unreadable"; setting: string }[];
}

export const getOperations = (tok: Tok) => apiJson<Operations>("/admin/operations", { staffToken: tok });
export const getAiQuality = (tok: Tok) => apiJson<AiQuality>("/admin/ai-quality", { staffToken: tok });
export const getHealth = (tok: Tok) => apiJson<Health>("/admin/health", { staffToken: tok });
