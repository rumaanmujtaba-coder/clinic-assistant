import { useCallback, useEffect, useRef, useState } from "react";
import { useLocation } from "react-router";
import { cancel, listAppointments, listMyMessages, listVisitSummaries, reschedule } from "../../api/patient";
import type {
  PatientAppointment,
  PatientBookingResult,
  PatientMessage,
  PatientVisitSummaries,
  PatientVisitSummary,
} from "../../api/types";
import { fmtDateTime, fmtDay, textLang, todayLocal } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { ApptBadge } from "../../components/StateBadges";
import { AlertBanner } from "../../components/AlertBanner";
import { Button } from "../../components/Button";
import { StatRow } from "../../components/StatRow";
import { Loading } from "../../components/Loading";
import { BookingResultView, type ResultKind } from "../../patient/BookingResultView";
import { isSessionEnded, patientErrorKey } from "../../patient/errors";
import { When } from "../../components/When";
import { usePatientSession } from "../../patient/PatientSession";
import { SlotFinder } from "../../patient/SlotFinder";
import { VerifyIdentity } from "../../patient/VerifyIdentity";

type SummaryLang = "en" | "ur";

// One approved after-visit summary (ADR 0007, ADR 0034): only languages a clinician approved are
// ever returned; the patient's preferred language is shown first, the other one on request.
function VisitSummary({ s, preferred }: { s: PatientVisitSummary; preferred: SummaryLang }) {
  const { t, lang } = useI18n();
  const available = (["en", "ur"] as const).filter((l) => Boolean(s.texts[l]));
  const [shown, setShown] = useState<SummaryLang>(available.includes(preferred) ? preferred : available[0]);
  if (available.length === 0) return null;
  const other = available.find((l) => l !== shown);
  const hid = `visit-summary-${s.id}-h`;
  return (
    <li className="card stack" data-testid="visit-summary" aria-labelledby={hid}>
      <h3 id={hid}>
        {t("book.summary.title", { date: fmtDay(s.visit_date, lang) })}
      </h3>
      <p className="muted">
        {t("book.summary.clinician")} <span dir="auto">{s.clinician_name}</span>
      </p>
      <p className="visit-summary__body" dir={shown === "ur" ? "rtl" : "ltr"} lang={shown} data-testid="visit-summary-body">
        {s.texts[shown]}
      </p>
      {other && (
        <div className="row">
          <Button
            variant="secondary"
            patient
            lang={other}
            dir={other === "ur" ? "rtl" : "ltr"}
            onClick={() => setShown(other)}
          >
            {t(other === "ur" ? "book.summary.showUr" : "book.summary.showEn")}
          </Button>
        </div>
      )}
    </li>
  );
}

// Staff-written messages that passed the outbound checks (detectors + guard B, ADR 0022), for the
// verified patient only. Human-authored text, shown as plain text with dir="auto". Approved visit
// summaries appear here too; if they cannot be loaded, the rest of the page is unaffected.
function ClinicMessages({ token }: { token: string }) {
  const { t, lang } = useI18n();
  const [items, setItems] = useState<PatientMessage[] | null>(null);
  const [summaries, setSummaries] = useState<PatientVisitSummaries | null>(null);
  useEffect(() => {
    let cancelled = false;
    listMyMessages(token).then(
      (m) => !cancelled && setItems(m),
      () => !cancelled && setItems([]),
    );
    listVisitSummaries(token).then(
      (v) => !cancelled && setSummaries(v),
      () => !cancelled && setSummaries(null),
    );
    return () => {
      cancelled = true;
    };
  }, [token]);
  // Opened from the home page's "Messages" card (#messages): go there once the list is in.
  const { hash } = useLocation();
  const headRef = useRef<HTMLHeadingElement>(null);
  const loaded = items !== null;
  useEffect(() => {
    if (!loaded || hash !== "#messages") return;
    headRef.current?.focus();
    headRef.current?.scrollIntoView?.({ block: "start" });
  }, [loaded, hash]);
  const visits = (summaries?.summaries ?? []).filter((s) => s.texts && (s.texts.en || s.texts.ur));
  const hasMsgs = Boolean(items && items.length > 0);
  if (!hasMsgs && visits.length === 0) return null;
  return (
    <section className="stack" aria-labelledby="clinic-msgs-h" data-testid="clinic-messages">
      <h2 id="clinic-msgs-h" ref={headRef} tabIndex={-1}>{t("book.msgs.title")}</h2>
      <p className="muted">{t("book.msgs.intro")}</p>
      {visits.length > 0 && (
        <ul className="appt-list" aria-label={t("book.summary.list")} data-testid="visit-summaries">
          {visits.map((s) => (
            <VisitSummary key={s.id} s={s} preferred={summaries?.preferred_language === "ur" ? "ur" : "en"} />
          ))}
        </ul>
      )}
      {hasMsgs && (
        <ul className="appt-list">
          {items!.map((m) => (
            <li key={m.id} className="card stack clinic-msg">
              <p className="muted">
                <bdi>{fmtDateTime(m.created_at, lang)}</bdi>
              </p>
              <p dir="auto" lang={textLang(m.body)} className="visit-summary__body">{m.body}</p>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

// /book/appointments: the verified patient's own appointments (administrative fields only:
// provider, date/time, location, status; H12-C3, ADR 0022); reschedule and cancel.
export function AppointmentsPage() {
  const { t, lang } = useI18n();
  const { token, clear } = usePatientSession();
  const [items, setItems] = useState<PatientAppointment[] | null>(null);
  const [result, setResult] = useState<{ r: PatientBookingResult; kind: ResultKind } | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [confirmCancel, setConfirmCancel] = useState<string | null>(null);
  const [moving, setMoving] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const resultRef = useRef<HTMLDivElement>(null);

  const fail = useCallback(
    (err: unknown) => {
      if (isSessionEnded(err)) {
        clear();
        setError("book.error.sessionEnded");
      } else setError(patientErrorKey(err));
    },
    [clear],
  );

  const load = useCallback(async () => {
    if (!token) return;
    try {
      setItems(await listAppointments(token));
    } catch (err) {
      setItems([]);
      fail(err);
    }
  }, [token, fail]);

  useEffect(() => {
    setItems(null);
    void load();
  }, [load]);

  useEffect(() => {
    if (result) resultRef.current?.focus();
  }, [result]);

  async function act(fn: () => Promise<PatientBookingResult>, kind: ResultKind) {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const r = await fn();
      setResult({ r, kind });
      setConfirmCancel(null);
      setMoving(null);
      await load();
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  const upcoming = (items ?? []).filter((a) => a.status === "booked" && new Date(a.starts_at).getTime() > Date.now()).sort((a, b) => a.starts_at.localeCompare(b.starts_at));

  return (
    <div className="stack">
      <h1>{t("book.appts.title")}</h1>
      {result && (
        <div ref={resultRef} tabIndex={-1}>
          <BookingResultView result={result.r} kind={result.kind} />
        </div>
      )}
      {error && (
        <div role="alert">
          <AlertBanner kind="warning" title={t("book.error.title")}>
            {t(error)}
          </AlertBanner>
        </div>
      )}
      {!token ? (
        <>
          <p className="muted">{t("book.appts.verifyFirst")}</p>
          <VerifyIdentity onVerified={() => setError(null)} />
        </>
      ) : items === null ? (
        <Loading />
      ) : items.length === 0 ? (
        <>
          <p className="empty-state">{t("book.appts.none")}</p>
          <ClinicMessages token={token} />
        </>
      ) : (
        <>
        <StatRow
          label={t("stats.label")}
          items={[
            { key: "upcoming", icon: "calendar", label: t("stats.upcoming"), n: upcoming.length },
            ...(upcoming[0] ? [{ key: "next", icon: "clock" as const, label: t("home.next"), n: <When at={upcoming[0].starts_at} /> }] : []),
          ]}
        />
        <ul className="appt-list" aria-label={t("book.appts.title")}>
          {items.map((a) => {
            const active = a.status === "booked" && new Date(a.starts_at).getTime() > Date.now();
            return (
              <li key={a.id} className={`card stack appt${active ? "" : " appt--past"}`} data-testid="appointment">
                <h2 className="appt__when">
                  <bdi>{fmtDateTime(a.starts_at, lang)}</bdi>
                </h2>
                <p>
                  <span dir="auto">{a.provider_name}</span> · <span dir="auto">{lang === "ur" ? a.location.ur : a.location.en}</span>
                </p>
                <p>
                  {t("book.appts.status")} <strong><ApptBadge status={a.status} /></strong>
                </p>
                {active && (
                  <div className="row">
                    <Button variant="secondary" patient onClick={() => setMoving(moving === a.id ? null : a.id)} aria-expanded={moving === a.id}>
                      {t("book.appts.reschedule")}
                    </Button>
                    {confirmCancel === a.id ? (
                      <>
                        <span>{t("book.appts.cancelConfirm")}</span>
                        <Button variant="secondary" patient loading={busy} onClick={() => act(() => cancel(token, a.id), "cancelled")}>
                          {t("book.appts.cancelYes")}
                        </Button>
                        <Button variant="ghost" patient onClick={() => setConfirmCancel(null)}>
                          {t("book.appts.cancelNo")}
                        </Button>
                      </>
                    ) : (
                      <Button variant="secondary" patient onClick={() => setConfirmCancel(a.id)}>
                        {t("book.appts.cancel")}
                      </Button>
                    )}
                  </div>
                )}
                {active && moving === a.id && (
                  <section className="stack" aria-label={t("book.appts.pickNew")}>
                    <h3>{t("book.appts.pickNew")}</h3>
                    <SlotFinder
                      initialProvider={a.provider_id}
                      initialDate={todayLocal(new Date(a.starts_at))}
                      excludeSlotId={a.slot_id}
                      chooseLabel={(s) => t("book.appts.moveTo", { when: fmtDateTime(s.starts_at, lang), provider: s.provider_name })}
                      onChoose={(s) => void act(() => reschedule(token, a.id, s.id), "rescheduled")}
                    />
                  </section>
                )}
              </li>
            );
          })}
        </ul>
        <ClinicMessages token={token} />
        </>
      )}
    </div>
  );
}
