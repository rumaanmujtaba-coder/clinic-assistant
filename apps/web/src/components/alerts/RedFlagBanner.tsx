import type { ReactNode } from "react";
import { textLang } from "../../format";
import { useI18n } from "../../i18n/I18nProvider";
import "./redflag.css";

// Red-flag alert (H17-C1, H17-C2; ui-guidelines §3):
// - full width, reserved colour, icon + plain-language text (what, which patient, when);
// - role="alert"; identical structure in both modes; no animation;
// - CANNOT be dismissed without an action: there is no close button, no auto-hide, no Escape
//   handling. The only controls are the three actions. The banner stays mounted until its
//   owner removes it after an action has been recorded (the action is audited by the backend
//   endpoint that onAction calls; that endpoint arrives with the front-desk queue, Phase 6.2).
export type RedFlagAction = "takeOver" | "assign" | "call";
export const RED_FLAG_ACTIONS: readonly RedFlagAction[] = ["takeOver", "assign", "call"];

export function RedFlagBanner({ title, patient, when, onAction, busy = false }: {
  title: ReactNode;
  patient: string;
  when: string;
  onAction: (action: RedFlagAction) => void;
  busy?: boolean;
}) {
  const { t } = useI18n();
  return (
    <div className="redflag-banner" role="alert" data-testid="redflag-banner">
      <span className="redflag-banner__icon" aria-hidden="true">⚠</span>
      <div className="redflag-banner__content">
        <p className="redflag-banner__title">
          <span>{t("redflag.label")}:</span> <span dir="auto">{title}</span>
        </p>
        <p className="redflag-banner__meta">
          <bdi>{t("redflag.patient", { patient })}</bdi> · <bdi>{t("redflag.when", { when })}</bdi>
        </p>
      </div>
      <div className="redflag-banner__actions" role="group" aria-label={t("redflag.actionsLabel")}>
        <button type="button" className="btn btn--emergency" disabled={busy} onClick={() => onAction("takeOver")}>
          {t("redflag.takeOver")}
        </button>
        <button type="button" className="btn btn--emergency-secondary" disabled={busy} onClick={() => onAction("assign")}>
          {t("redflag.assign")}
        </button>
        <button type="button" className="btn btn--emergency-secondary" disabled={busy} onClick={() => onAction("call")}>
          {t("redflag.call")}
        </button>
      </div>
    </div>
  );
}

// Every open red flag in one box for the staff HOME pages (owner decision 2026-12-31): icon + text,
// the same reserved look, above everything else. role="alert" while any of them still waits for an
// action. It has no control of its own; the full banners with all three actions are on the Live queue.
export function RedFlagPanel({ waiting, head, children, testId }: { waiting: number; head: ReactNode; children: ReactNode; testId?: string }) {
  return (
    <section className="redflag-banner redflag-panel" role={waiting > 0 ? "alert" : undefined} data-testid={testId}>
      <div className="redflag-panel__head">
        <span className="redflag-banner__icon" aria-hidden="true">⚠</span>
        {head}
      </div>
      {children}
    </section>
  );
}

// The same reserved look for a PATIENT who is in an emergency (/call): icon + text, role="alert",
// full width. It has no controls at all, so it cannot be hidden; it stays until its owner ends it.
export function PatientEmergencyNotice({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="redflag-banner redflag-banner--patient" role="alert">
      <span className="redflag-banner__icon" aria-hidden="true">⚠</span>
      <div className="redflag-banner__content">
        <p className="redflag-banner__title">{title}</p>
        <p className="redflag-banner__meta">{children}</p>
      </div>
    </div>
  );
}

// The approved emergency advice inside the patient's chat: still a chat bubble, in the reserved
// look, with icon and label. The server's text is shown exactly as it came.
export function EmergencyMessage({ meta, text }: { meta: ReactNode; text: string }) {
  const { t } = useI18n();
  return (
    <div className="bubble bubble--assistant redflag-banner redflag-banner--patient redflag-banner--bubble" role="alert" data-testid="chat-emergency">
      <span className="redflag-banner__icon" aria-hidden="true">⚠</span>
      <div className="redflag-banner__content">
        <p className="redflag-banner__title">{t("urgency.emergency")}</p>
        <p className="bubble__text" dir="auto" lang={textLang(text)}>{text}</p>
        <span className="redflag-banner__meta">{meta}</span>
      </div>
    </div>
  );
}
