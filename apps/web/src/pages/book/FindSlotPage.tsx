import { useEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { book } from "../../api/patient";
import type { PatientBookingResult, Slot } from "../../api/types";
import { fmtDateTime } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { AlertBanner } from "../../components/AlertBanner";
import { Button } from "../../components/Button";
import { BookingResultView } from "../../patient/BookingResultView";
import { isSessionEnded, patientErrorKey } from "../../patient/errors";
import { usePatientSession } from "../../patient/PatientSession";
import { SlotFinder, useSpecialtyLabel } from "../../patient/SlotFinder";
import { PatientHome, type FinderStart } from "./PatientHome";
import { VerifyIdentity } from "../../patient/VerifyIdentity";

// /book: find an open slot (public), then verify identity, then confirm the booking.
export function FindSlotPage() {
  const { t, lang } = useI18n();
  const specialtyLabel = useSpecialtyLabel();
  const { token, clear } = usePatientSession();
  const [selected, setSelected] = useState<Slot | null>(null);
  const [result, setResult] = useState<PatientBookingResult | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [busy, setBusy] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [start, setStart] = useState<FinderStart>({ specialty: "", provider: "" });
  const findRef = useRef<HTMLHeadingElement>(null);
  const panelRef = useRef<HTMLHeadingElement>(null);
  const resultRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (selected) panelRef.current?.focus();
  }, [selected]);
  useEffect(() => {
    if (result) resultRef.current?.focus();
  }, [result]);

  async function confirm() {
    if (!selected || !token) return;
    setBusy(true);
    setError(null);
    try {
      setResult(await book(token, selected.id));
      setSelected(null);
      setRefreshKey((k) => k + 1);
    } catch (err) {
      if (isSessionEnded(err)) {
        clear();
        setError("book.error.sessionEnded");
      } else {
        const key = patientErrorKey(err);
        setError(key);
        if (key === "book.error.slotTaken") {
          setSelected(null);
          setRefreshKey((k) => k + 1);
        }
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack">
      <h1>{t("page.patient.booking.title")}</h1>
      <p className="muted">{t("book.find.intro")}</p>

      {result && (
        <div ref={resultRef} tabIndex={-1} className="stack">
          <BookingResultView result={result} kind="booked" />
          <p>
            <Link to="/book/appointments">{t("book.result.seeAppointments")}</Link>
          </p>
        </div>
      )}
      {error && (
        <div role="alert">
          <AlertBanner kind="warning" title={t("book.error.title")}>
            {t(error)}
          </AlertBanner>
        </div>
      )}

      {selected && (
        <section className="card card--live stack" aria-labelledby="chosen-slot-h" data-testid="chosen-slot">
          <h2 id="chosen-slot-h" ref={panelRef} tabIndex={-1}>
            {t("book.chosen.title")}
          </h2>
          <p className="lead">
            <bdi>{fmtDateTime(selected.starts_at, lang)}</bdi> · <span dir="auto">{selected.provider_name}</span> ·{" "}
            {specialtyLabel(selected.specialty)}
          </p>
          {token ? (
            <div className="row">
              <Button patient loading={busy} onClick={confirm}>
                {t("book.chosen.confirm")}
              </Button>
              <Button variant="secondary" patient onClick={() => setSelected(null)}>
                {t("book.chosen.other")}
              </Button>
            </div>
          ) : (
            <>
              <p>{t("book.chosen.verifyFirst")}</p>
              <VerifyIdentity />
              <Button variant="secondary" patient onClick={() => setSelected(null)}>
                {t("book.chosen.other")}
              </Button>
            </>
          )}
        </section>
      )}

      <PatientHome
        start={start}
        refreshKey={refreshKey}
        onStart={(s) => {
          setStart(s);
          findRef.current?.focus();
          findRef.current?.scrollIntoView?.({ block: "start", behavior: "smooth" });
        }}
      />

      <section className="stack" aria-labelledby="find-h">
        <h2 id="find-h" ref={findRef} tabIndex={-1}>{t("book.find.title")}</h2>
        <SlotFinder
          key={`${start.specialty}|${start.provider}`} // a chip or a doctor starts the search again
          initialSpecialty={start.specialty}
          initialProvider={start.provider}
          refreshKey={refreshKey}
          chooseLabel={(s) => t("book.find.chooseLabel", { when: fmtDateTime(s.starts_at, lang), provider: s.provider_name })}
          onChoose={(s) => {
            setResult(null);
            setError(null);
            setSelected(s);
          }}
        />
        <p className="muted">
          {t("book.find.waitlistHint")} <Link to="/book/waitlist">{t("nav.book.waitlist")}</Link>
        </p>
      </section>
    </div>
  );
}
