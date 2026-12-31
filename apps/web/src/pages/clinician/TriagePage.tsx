import { useCallback, useEffect, useState, type ReactNode } from "react";
import { ApiError } from "../../api/http";
import { allowedLevels, confirmTriage, getTriageDrafts, type TriageDraft, type TriageLevel } from "../../api/triage";
import { fmtDateTime } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { Reasons } from "../../components/Reasons";
import { Button } from "../../components/Button";
import { Icon } from "../../components/Icon";
import { Loading } from "../../components/Loading";
import { Select, TextArea } from "../../components/Field";
import { ErrorText, UrgencyBadge, staffErrorKey, useStaffToken } from "../frontdesk/shared";

// Nurse triage console (ADR 0024 §4; H02-C1, H02-C2). A DRAFT proposal never takes effect until a
// nurse or clinician confirms it or changes it with a reason. Both go through one audited server
// function; levels below an open escalation are not offered here and are refused by Postgres.
function errKey(err: unknown): MessageKey {
  if (err instanceof ApiError && err.status === 409) {
    if (err.detail === "below_escalation_floor") return "triage.error.belowFloor";
    if (err.detail === "reason_required") return "triage.error.reason";
    return "triage.error.notDraft";
  }
  return staffErrorKey(err);
}

function Row({ label, testId, children }: { label: string; testId?: string; children: ReactNode }) {
  return (
    <div className="kv__row" data-testid={testId}>
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function DraftCard({ d, onDone }: { d: TriageDraft; onDone: () => void }) {
  const { t, tOr, lang } = useI18n();
  const token = useStaffToken();
  // Only levels the server accepts; the served proposal is never below the floor (E-x), so the
  // confirm button never offers a refused action.
  const levels = d.allowed_levels ?? allowedLevels(d.floor);
  const [level, setLevel] = useState<TriageLevel>(d.proposed);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<MessageKey | null>(null);
  const [reasonErr, setReasonErr] = useState<string | undefined>();
  const changing = level !== d.proposed;

  async function submit() {
    if (changing && !reason.trim()) {
      setReasonErr(t("triage.error.reason"));
      return;
    }
    setReasonErr(undefined);
    setBusy(true);
    setError(null);
    try {
      await confirmTriage(token, d.id, level, changing ? reason.trim() : undefined);
      onDone();
    } catch (err) {
      setError(errKey(err));
    } finally {
      setBusy(false);
    }
  }

  const hid = `triage-${d.id}-h`;
  return (
    <section className="card stack" aria-labelledby={hid} data-testid="triage-draft">
      <h2 id={hid}>
        {d.patient ? (
          <span dir="auto">{d.patient.name} · {d.patient.mrn}</span>
        ) : (
          <span data-testid="triage-unverified">{t("triage.unverified")}</span>
        )}
      </h2>
      {d.patient?.linked_via === "conversation" && (
        <p className="note" data-testid="triage-linked">
          {t("triage.linkedLater")}
        </p>
      )}
      <p className="muted">{fmtDateTime(d.created_at, lang)}</p>
      <dl className="kv">
        <Row label={t("triage.proposed")}>
          <UrgencyBadge level={d.proposed} /> <span className="muted">({t("triage.draft")})</span>
          {d.raised_to_floor && d.stored_proposed && (
            <p className="note" data-testid="triage-raised">
              {t("triage.raisedToFloor", { stored: t(`urgency.${d.stored_proposed}` as MessageKey) })}
            </p>
          )}
        </Row>
        {d.open_escalations.length > 0 && (
          <Row label={t("triage.openEscalations")} testId="triage-floor">
            {d.open_escalations.map((e) => tOr(`urgency.${e}`, e)).join(lang === "ur" ? "، " : ", ")} — {t("triage.floor")}: <UrgencyBadge level={d.floor} />
          </Row>
        )}
        <Row label={t("triage.complaint")}>
          <span dir="auto">{d.complaint ?? "—"}</span>
        </Row>
        {Object.entries(d.answers).map(([q, a]) => (
          <Row key={q} label={q}>
            <code>{a}</code>
          </Row>
        ))}
        <Row label={t("triage.rationale")}>
          <Reasons codes={d.rationale} />
        </Row>
      </dl>
      <Select
        label={t("triage.level")}
        value={level}
        onChange={(e) => setLevel(e.target.value as TriageLevel)}
        options={levels.map((l) => ({ value: l, label: t(`urgency.${l}` as MessageKey) }))}
        hint={d.floor !== "routine" ? t("triage.floorHint") : undefined}
      />
      {changing && (
        <TextArea label={t("triage.reason")} value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)} error={reasonErr} />
      )}
      <ErrorText k={error} />
      <div className="row">
        <Button loading={busy} onClick={() => void submit()}>
          {changing ? t("triage.change") : t("triage.confirm")}
        </Button>
      </div>
    </section>
  );
}

export function TriagePage() {
  const { t } = useI18n();
  const token = useStaffToken();
  const [items, setItems] = useState<TriageDraft[] | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(0); // how many this visit: a new key shows the confirmation again

  const load = useCallback(async () => {
    setBusy(true);
    try {
      setItems(await getTriageDrafts(token));
      setError(null);
    } catch (err) {
      setItems([]);
      setError(staffErrorKey(err));
    } finally {
      setBusy(false);
    }
  }, [token]);

  useEffect(() => {
    void load();
  }, [load]);

  return (
    <div className="stack fd-page">
      <div className="row page-head">
        <h1>{t("page.clinician.triage.title")}</h1>
        <Button variant="secondary" icon={<Icon name="refresh" />} loading={busy} onClick={() => void load()}>
          {t("fd.refresh")}
        </Button>
      </div>
      <p className="muted">{t("page.clinician.triage.body")}</p>
      {done > 0 && (
        <p key={done} className="saved-note" role="status">
          {t("triage.saved")}
        </p>
      )}
      <ErrorText k={error} />
      {items === null && <Loading />}
      {items !== null && items.length === 0 && !error && <p className="empty-state">{t("triage.empty")}</p>}
      {items?.map((d) => (
        <DraftCard
          key={d.id}
          d={d}
          onDone={() => {
            setDone((n) => n + 1);
            void load();
          }}
        />
      ))}
    </div>
  );
}
