import { useState, type FormEvent } from "react";
import { ApiError } from "../../api/http";
import { searchPatients } from "../../api/frontdesk";
import type { PatientHit, Priority, Urgency } from "../../api/types";
import { useAuth } from "../../auth/AuthProvider";
import { fmtDay } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { Button } from "../../components/Button";
import { TextInput } from "../../components/Field";

// Urgency / priority: icon + text (never colour alone). Deliberately NOT the reserved red-flag
// styling (H17-C1): plain badges in the neutral / warning / accent tones.
const URGENCY: Record<Urgency | Priority, { icon: string; label: MessageKey; tone: "" | "badge--warning" | "badge--accent" }> = {
  emergency: { icon: "‼", label: "urgency.emergency", tone: "badge--warning" },
  urgent: { icon: "⚠", label: "urgency.urgent", tone: "badge--warning" },
  review: { icon: "◔", label: "urgency.review", tone: "badge--accent" },
  info: { icon: "ℹ", label: "urgency.info", tone: "" },
  soon: { icon: "◔", label: "urgency.soon", tone: "badge--accent" },
  routine: { icon: "○", label: "urgency.routine", tone: "" },
};

export function UrgencyBadge({ level }: { level: Urgency | Priority }) {
  const { t } = useI18n();
  const u = URGENCY[level] ?? URGENCY.info;
  return (
    <span className={`badge ${u.tone}`} data-urgency={level}>
      <span className="badge__icon" aria-hidden="true">{u.icon}</span>
      <span className="badge__text">{t(u.label)}</span>
    </span>
  );
}

export type TriageLevel = "emergency" | "urgent" | "soon" | "routine";

/** Triage visibility (ADR 0037): the nurse-confirmed level, else the proposed one (marked). */
export function TriageBadge({ level, confirmed }: { level: TriageLevel; confirmed: boolean }) {
  const { t } = useI18n();
  return (
    <span className={`badge triage-badge${confirmed ? "" : " triage-badge--proposed"}`} data-testid="triage-badge" data-level={level} data-confirmed={confirmed}>
      <span className="badge__text">
        {t("fd.triage.badge", { level: t(`urgency.${level}` as MessageKey) })} · {t(confirmed ? "fd.triage.confirmed" : "fd.triage.proposed")}
      </span>
    </span>
  );
}

export function useStaffToken(): string | null {
  return useAuth().token;
}

export function staffErrorKey(err: unknown): MessageKey {
  if (err instanceof ApiError) {
    if (err.status === 409 && err.detail === "slot_taken") return "fd.error.slotTaken";
    if (err.status === 409 && err.detail === "offer_not_live") return "book.error.offerNotLive";
    if (err.status === 401) return "fd.error.signedOut";
    if (err.status === 403) return "fd.error.forbidden";
    if (err.status === 404) return "fd.error.notFound";
    if (err.status === 422) return "fd.error.invalid";
    if (err.status === 0) return "fd.error.network";
  }
  return "fd.error.generic";
}

export function ErrorText({ k }: { k: MessageKey | null }) {
  const { t } = useI18n();
  if (!k) return null;
  return (
    <p className="field__error" role="alert">
      <span aria-hidden="true">⚠</span> {t(k)}
    </p>
  );
}

// Patient search for staff (GET /frontdesk/patients?q=, MRN, name or phone; ≥ 2 characters).
export function PatientSearch({ selected, onSelect, label }: { selected: PatientHit | null; onSelect: (p: PatientHit) => void; label?: string }) {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<PatientHit[] | null>(null);
  const [err, setErr] = useState<string | undefined>();
  const [apiErr, setApiErr] = useState<MessageKey | null>(null);
  const [busy, setBusy] = useState(false);

  async function search(e: FormEvent) {
    e.preventDefault();
    if (q.trim().length < 2) {
      setErr(t("fd.search.tooShort"));
      return;
    }
    setErr(undefined);
    setApiErr(null);
    setBusy(true);
    try {
      setHits(await searchPatients(token, q.trim()));
    } catch (e2) {
      setHits(null);
      setApiErr(staffErrorKey(e2));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack patient-search">
      <form className="row search-row" onSubmit={search} noValidate role="search">
        <TextInput label={label ?? t("fd.search.label")} hint={t("fd.search.hint")} kind="search" value={q} onChange={(e) => setQ(e.target.value)} error={err} />
        <Button type="submit" variant="secondary" loading={busy}>
          {t("fd.search.submit")}
        </Button>
      </form>
      <ErrorText k={apiErr} />
      {hits && hits.length === 0 && <p className="muted">{t("fd.search.none")}</p>}
      {hits && hits.length > 0 && (
        <ul className="hit-list" aria-label={t("fd.search.results")}>
          {hits.map((p) => (
            <li key={p.id}>
              <button type="button" className={`hit ${selected?.id === p.id ? "hit--selected" : ""}`} aria-pressed={selected?.id === p.id} onClick={() => onSelect(p)} data-testid="patient-hit">
                <span dir="auto" className="hit__name">{p.name}</span>
                <span className="muted">
                  <bdi>{p.mrn}</bdi> · <bdi>{fmtDay(p.date_of_birth, lang)}</bdi>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      {selected && (
        <p data-testid="selected-patient">
          {t("fd.search.selected")} <strong dir="auto">{selected.name}</strong> (<bdi>{selected.mrn}</bdi>)
        </p>
      )}
    </div>
  );
}
