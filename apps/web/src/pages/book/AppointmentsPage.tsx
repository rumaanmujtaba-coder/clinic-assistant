import { useCallback, useEffect, useRef, useState } from "react";
import { cancel, listAppointments, reschedule } from "../../api/patient";
import type { Appointment, BookingResult } from "../../api/types";
import { fmtDateTime, todayLocal } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { AlertBanner } from "../../components/AlertBanner";
import { Button } from "../../components/Button";
import { BookingResultView, type ResultKind } from "../../patient/BookingResultView";
import { isSessionEnded, patientErrorKey } from "../../patient/errors";
import { usePatientSession } from "../../patient/PatientSession";
import { SlotFinder, useSpecialtyLabel } from "../../patient/SlotFinder";
import { VerifyIdentity } from "../../patient/VerifyIdentity";

export const APPT_STATUS_KEY: Record<Appointment["status"], MessageKey> = {
  booked: "appt.status.booked",
  cancelled: "appt.status.cancelled",
  completed: "appt.status.completed",
  no_show: "appt.status.no_show",
};

// /book/appointments: the verified patient's own appointments; reschedule and cancel.
export function AppointmentsPage() {
  const { t, lang } = useI18n();
  const specialtyLabel = useSpecialtyLabel();
  const { token, clear } = usePatientSession();
  const [items, setItems] = useState<Appointment[] | null>(null);
  const [result, setResult] = useState<{ r: BookingResult; kind: ResultKind } | null>(null);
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

  async function act(fn: () => Promise<BookingResult>, kind: ResultKind) {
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
        <p className="muted" role="status">
          {t("common.loading")}
        </p>
      ) : items.length === 0 ? (
        <p className="muted">{t("book.appts.none")}</p>
      ) : (
        <ul className="appt-list" aria-label={t("book.appts.title")}>
          {items.map((a) => {
            const active = a.status === "booked" && new Date(a.starts_at).getTime() > Date.now();
            return (
              <li key={a.id} className="card stack appt" data-testid="appointment">
                <h2 className="appt__when">
                  <bdi>{fmtDateTime(a.starts_at, lang)}</bdi>
                </h2>
                <p>
                  <span dir="auto">{a.provider_name}</span> · {specialtyLabel(a.specialty)}
                </p>
                <p>
                  {t("book.appts.status")} <strong>{t(APPT_STATUS_KEY[a.status] ?? "appt.status.booked")}</strong>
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
                      initialSpecialty={a.specialty}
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
      )}
    </div>
  );
}
