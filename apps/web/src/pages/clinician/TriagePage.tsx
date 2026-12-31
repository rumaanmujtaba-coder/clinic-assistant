import { useCallback, useEffect, useState, type ReactNode } from "react";
import { ApiError } from "../../api/http";
import { allowedLevels, confirmTriage, getTriageDrafts, type TriageDraft, type TriageLevel } from "../../api/triage";
import { fmtDateTime } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { CodeTip, Reasons } from "../../components/Reasons";
import { words } from "../../templates";
import { Button } from "../../components/Button";
import { Icon } from "../../components/Icon";
import { Loading } from "../../components/Loading";
import { RecordList } from "../../components/RecordList";
import { SlideOver } from "../../components/SlideOver";
import { StatRow } from "../../components/StatRow";
import { SeverityPill, severityTone } from "../../components/StatusBadge";
import { Waiting, oldest, useAge } from "../../components/Waiting";
import { useList } from "../../components/useList";
import { When } from "../../components/When";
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

function DraftCard({ d, onDone, onClose }: { d: TriageDraft; onDone: () => void; onClose: () => void }) {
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

  return (
    <SlideOver
      testId="triage-draft"
      onClose={onClose}
      title={
        d.patient ? (
          <span dir="auto">{d.patient.name} · <bdi className="nowrap">{d.patient.mrn}</bdi></span>
        ) : (
          <span data-testid="triage-unverified">{t("triage.unverified")}</span>
        )
      }
    >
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
          <Row key={q} label={tOr(`intake.q.${q}`, words(q))}>
            <CodeTip text={tOr(`intake.a.${q}.${a}`, words(a))} codes={[`${q}: ${a}`]} />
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
    </SlideOver>
  );
}

export function TriagePage() {
  const { t, tOr, lang } = useI18n();
  const token = useStaffToken();
  const [openId, setOpenId] = useState<string | null>(null);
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

  const open = items?.find((d) => d.id === openId) ?? null;
  const name = (d: TriageDraft) => d.patient?.name ?? t("triage.unverified");
  const age = useAge();
  const high = (d: TriageDraft) => d.proposed === "emergency" || d.proposed === "urgent";
  const longest = oldest(items ?? [], (d) => d.created_at);
  const { shown, toolbar, nothing, pick } = useList(items, {
    quick: { high, unverified: (d) => !d.patient, longest: (d) => d.id === longest?.id },
    text: (d) => `${name(d)} ${d.patient?.mrn ?? ""} ${d.complaint ?? ""}`,
    searchLabel: t("triage.search"),
    filters: [
      { key: "level", label: t("triage.proposed"), get: (d) => d.proposed, name: (v) => t(`urgency.${v}` as MessageKey) },
      { key: "patient", label: t("esc.filter.verified"), get: (d) => (d.patient ? "yes" : "no"), name: (v) => t(v === "yes" ? "esc.filter.verified.yes" : "esc.filter.verified.no") },
    ],
    sorts: [
      { key: "server", label: t("sort.queueOrder") },
      { key: "newest", label: t("sort.newest"), cmp: (a, b) => b.created_at.localeCompare(a.created_at) },
      { key: "oldest", label: t("sort.oldest"), cmp: (a, b) => a.created_at.localeCompare(b.created_at) },
    ],
  });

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
      {items && !(error && items.length === 0) && (
        <StatRow
          label={t("stats.label")}
          items={[
            { key: "all", icon: "triage", label: t("home.clinical.triage"), n: items.length },
            { key: "high", icon: "flag", label: t("stats.proposedHigh"), n: items.filter(high).length, ...pick("high") },
            { key: "unverified", icon: "person", label: t("esc.unverified"), n: items.filter((d) => !d.patient).length, ...pick("unverified") },
            { key: "longest", icon: "clock", label: t("stats.longest"), n: (longest && age(longest.created_at)) ?? 0, ...pick("longest") },
          ]}
        />
      )}
      {toolbar}
      {/* One draft at a time, opened by the nurse. After saving it closes and the next one is NOT
          opened by itself: a second click must never confirm another patient's level. */}
      {open && (
        <DraftCard
          key={open.id}
          d={open}
          onClose={() => setOpenId(null)}
          onDone={() => {
            setDone((n) => n + 1);
            setOpenId(null);
            void load();
          }}
        />
      )}
      {items !== null && items.length > 0 && shown.length === 0 && nothing}
      {shown.length > 0 && (
        <RecordList
          caption={t("page.clinician.triage.title")}
          rows={shown}
          rowKey={(d) => d.id}
          onOpen={(d) => setOpenId(d.id)}
          selected={openId}
          tone={(d) => severityTone(d.proposed)}
          columns={[
            // The complaint in the patient's own words; without one, the reasons for the proposal.
            { key: "complaint", line: 1, header: t("triage.complaint"), render: (d) => (d.complaint ? <span dir="auto">{d.complaint}</span> : d.rationale.length ? <Reasons codes={d.rationale} /> : t("triage.proposed")) },
            {
              key: "level",
              line: 1,
              header: t("triage.proposed"),
              render: (d) => (
                <>
                  <SeverityPill level={d.proposed} /> <span className="muted">({t("triage.draft")})</span>
                </>
              ),
            },
            { key: "patient", line: 2, header: t("esc.col.patient"), render: (d) => <span dir="auto">{name(d)}</span> },
            { key: "mrn", line: 2, header: t("fd.col.mrn"), render: (d) => (d.patient ? <bdi className="nowrap">{d.patient.mrn}</bdi> : null) },
            {
              key: "floor",
              line: 2,
              header: t("triage.openEscalations"),
              render: (d) => (d.open_escalations.length ? `${t("triage.openEscalations")}: ${d.open_escalations.map((e) => tOr(`urgency.${e}`, e)).join(lang === "ur" ? "، " : ", ")}` : null),
            },
            { key: "time", line: 2, header: t("fd.col.time"), render: (d) => <When at={d.created_at} /> },
            { key: "age", line: 2, header: t("age.label"), render: (d) => <Waiting since={d.created_at} /> },
            {
              key: "open",
              line: "end",
              header: t("fd.col.actions"),
              render: (d) => (
                <Button className="btn--sm" aria-label={t("triage.openLabel", { name: name(d) })} onClick={() => setOpenId(d.id)} data-testid="triage-open">
                  {t("triage.open")}
                </Button>
              ),
            },
          ]}
        />
      )}
    </div>
  );
}
