import type { Area } from "../auth/roles";
import type { IconName } from "../components/Icon";
import type { MessageKey } from "../i18n/I18nProvider";

export interface NavItem { to: string; label: MessageKey; icon: IconName; home?: boolean }

export const STAFF_NAV: Record<Exclude<Area, "patient" | "components">, NavItem[]> = {
  frontdesk: [
    { to: "/staff/frontdesk/home", label: "nav.home", icon: "home", home: true },
    { to: "/staff/frontdesk/queue", label: "nav.frontdesk.queue", icon: "queue" },
    { to: "/staff/frontdesk/conversations", label: "nav.frontdesk.conversations", icon: "chats" },
    { to: "/staff/frontdesk/schedule", label: "nav.frontdesk.schedule", icon: "calendar" },
    { to: "/staff/frontdesk/waitlist", label: "nav.frontdesk.waitlist", icon: "hourglass" },
    { to: "/staff/frontdesk/messages", label: "nav.frontdesk.messages", icon: "mail" },
    { to: "/staff/frontdesk/callbacks", label: "nav.frontdesk.callbacks", icon: "callback" },
    { to: "/staff/frontdesk/patients", label: "nav.frontdesk.patients", icon: "person" },
    { to: "/staff/frontdesk/outbox", label: "nav.frontdesk.outbox", icon: "sms" },
  ],
  clinician: [
    { to: "/staff/clinician/home", label: "nav.home", icon: "home", home: true },
    { to: "/staff/clinician/reviews", label: "nav.clinician.reviews", icon: "review" },
    { to: "/staff/clinician/triage", label: "nav.clinician.triage", icon: "triage" },
    { to: "/staff/clinician/qa", label: "nav.clinician.qa", icon: "record" },
    { to: "/staff/clinician/escalations", label: "nav.clinician.escalations", icon: "flag" },
  ],
  admin: [
    { to: "/staff/admin/operations", label: "nav.admin.operations", icon: "operations" },
    { to: "/staff/admin/health", label: "nav.admin.health", icon: "health" },
    { to: "/staff/admin/quality", label: "nav.admin.quality", icon: "chart" },
    { to: "/staff/admin/audit", label: "nav.admin.audit", icon: "audit" },
    { to: "/staff/admin/templates", label: "nav.admin.templates", icon: "templates" },
    { to: "/staff/admin/home", label: "nav.home", icon: "home", home: true }, // shown first (navItems)
  ],
};

/** An area's links in menu order: its home first. */
export const navItems = (area: keyof typeof STAFF_NAV): NavItem[] => [...STAFF_NAV[area]].sort((a, b) => Number(Boolean(b.home)) - Number(Boolean(a.home)));
