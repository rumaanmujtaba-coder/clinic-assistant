import { useCallback, useEffect, useRef, useState } from "react";
import { bookFor, cancelFor, getSchedule, noShow, rescheduleFor } from "../../api/frontdesk";
import type { BookingResult, PatientHit, ProviderSchedule, ScheduleSlot } from "../../api/types";
import { fmtDateTime, fmtTime, todayLocal } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { AlertBanner } from "../../components/AlertBanner";
import { SpecialtyIcon } from "../../components/Icon";
import { Button } from "../../components/Button";
import { Loading } from "../../components/Loading";
import { Select, TextInput } from "../../components/Field";
import { Table } from "../../components/Table";
import { useSpecialtyLabel } from "../../patient/SlotFinder";
import { ApptBadge } from "../../components/StateBadges";
import { ErrorText, PatientSearch, staffErrorKey, useStaffToken } from "./shared";

const SLOT_STATUS_KEY: Record<ScheduleSlot["status"], MessageKey> = {
  open: "fd.slot.open",
  held: "fd.slot.held",
  booked: "fd.slot.booked",
  blocked: "fd.slot.blocked",
};

type Row = ScheduleSlot & { provider_name: string };

/** A date + open-slot picker backed by GET /frontdesk/schedule (used for rescheduling). */
function OpenSlotPicker({ initialDate, exclude, onPick, busy }: { initialDate: string; exclude: string; onPick: (slotId: string) => void; busy: boolean }) {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const [date, setDate] = useState(initialDate);
  const [options, setOptions] = useState<{ value: string; label: string }[]>([]);
  const [slotId, setSlotId] = useState("");
  const [err, setErr] = useState<string | undefined>();

  useEffect(() => {
    if (!date) return;
    let cancelled = false;
    getSchedule(token, date).then(
      (s) => {
        if (cancelled) return;
        const opts = s.flatMap((p) =>
          p.slots.filter((x) => x.status === "open" && x.slot_id !== exclude).map((x) => ({ value: x.slot_id, label: `${fmtTime(x.starts_at, lang)} · ${p.provider_name}` })),
        );
        setOptions(opts);
        setSlotId("");
      },
      () => !cancelled && setOptions([]),
    );
    return () => {
      cancelled = true;
    };
  }, [date, token, exclude, lang]);

  return (
    <div className="row picker">
      <TextInput label={t("fd.schedule.newDate")} kind="date" value={date} onChange={(e) => setDate(e.target.value)} />
      <Select
        label={t("fd.schedule.newSlot")}
        value={slotId}
        error={err}
        onChange={(e) => setSlotId(e.target.value)}
        options={[{ value: "", label: options.length ? t("fd.schedule.chooseSlot") : t("fd.schedule.noOpen") }, ...options]}
      />
      <Button
        loading={busy}
        onClick={() => {
          if (!slotId) {
            setErr(t("fd.schedule.chooseSlot"));
            return;
          }
          setErr(undefined);
          onPick(slotId);
        }}
      >
        {t("fd.schedule.moveHere")}
      </Button>
    </div>
  );
}

// Schedule for a day, per provider; cancel / no-show / reschedule booked appointments; book for
// a patient (patient search → choose an open slot in the table → book).
export function SchedulePage() {
  const { t, lang } = useI18n();
  const specialtyLabel = useSpecialtyLabel();
  const token = useStaffToken();
  const [date, setDate] = useState(todayLocal());
  const [schedule, setSchedule] = useState<ProviderSchedule[] | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [notice, setNotice] = useState<{ title: MessageKey; r: BookingResult } | null>(null);
  const [confirmCancel, setConfirmCancel] = useState<string | null>(null);
  const [moving, setMoving] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [patient, setPatient] = useState<PatientHit | null>(null);
  const [chosen, setChosen] = useState<Row | null>(null);
  const bookRef = useRef<HTMLHeadingElement>(null);

  const load = useCallback(async () => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) return;
    try {
      setSchedule(await getSchedule(token, date));
    } catch (err) {
      setSchedule([]);
      setError(staffErrorKey(err));
    }
  }, [token, date]);

  useEffect(() => {
    setSchedule(null);
    setChosen(null);
    void load();
  }, [load]);

  async function act(fn: () => Promise<BookingResult>, title: MessageKey) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const r = await fn();
      setNotice({ title, r });
      setConfirmCancel(null);
      setMoving(null);
      setChosen(null);
    } catch (err) {
      setError(staffErrorKey(err));
    } finally {
      setBusy(false);
      await load();
    }
  }

  function choose(row: Row) {
    setChosen(row);
    requestAnimationFrame(() => bookRef.current?.focus());
  }

  return (
    <div className="stack fd-page">
      <h1>{t("fd.schedule.title")}</h1>
      <div className="row">
        <TextInput label={t("fd.schedule.date")} kind="date" value={date} onChange={(e) => setDate(e.target.value)} />
      </div>
      {notice && (
        <div data-testid="fd-notice">
          <AlertBanner kind="info" title={t(notice.title)}>
            <bdi>{fmtDateTime(notice.r.appointment.starts_at, lang)}</bdi> · <span dir="auto">{notice.r.appointment.provider_name}</span>
            {notice.r.confirmation.sms_sent ? ` · ${t("fd.smsSent")}` : ` · ${t("fd.smsNotSent")}`}
          </AlertBanner>
        </div>
      )}
      <ErrorText k={error} />

      <section className="card stack" aria-labelledby="fd-book-h">
        <h2 id="fd-book-h" ref={bookRef} tabIndex={-1}>
          {t("fd.book.title")}
        </h2>
        <p className="muted">{t("fd.book.intro")}</p>
        <PatientSearch selected={patient} onSelect={setPatient} />
        <p data-testid="chosen-fd-slot">
          {t("fd.book.slot")}{" "}
          {chosen ? (
            <strong>
              <bdi>{fmtDateTime(chosen.starts_at, lang)}</bdi> · <span dir="auto">{chosen.provider_name}</span>
            </strong>
          ) : (
            <span className="muted">{t("fd.book.noSlot")}</span>
          )}
        </p>
        <div className="row">
          <Button disabled={!patient || !chosen} loading={busy} onClick={() => patient && chosen && act(() => bookFor(token, patient.id, chosen.slot_id), "fd.result.booked")}>
            {t("fd.book.submit")}
          </Button>
        </div>
      </section>

      {schedule === null ? (
        <Loading />
      ) : schedule.length === 0 ? (
        <p className="empty-state">{t("fd.schedule.empty")}</p>
      ) : (
        schedule.map((p) => {
          const rows: Row[] = p.slots.map((s) => ({ ...s, provider_name: p.provider_name }));
          return (
            <section key={p.provider_id} className="stack" aria-labelledby={`prov-${p.provider_id}`}>
              <h2 id={`prov-${p.provider_id}`} className="with-icon">
                <SpecialtyIcon code={p.specialty} />
                <span dir="auto">{p.provider_name}</span> <span className="muted">· {specialtyLabel(p.specialty)}</span>
              </h2>
              <Table
                caption={t("fd.schedule.caption", { provider: p.provider_name })}
                rows={rows}
                rowKey={(r) => r.slot_id}
                columns={[
                  { key: "time", header: t("fd.col.time"), render: (r) => <bdi>{`${fmtTime(r.starts_at, lang)}–${fmtTime(r.ends_at, lang)}`}</bdi> },
                  { key: "slot", header: t("fd.col.slot"), render: (r) => t(SLOT_STATUS_KEY[r.status] ?? "fd.slot.blocked") },
                  {
                    key: "patient",
                    header: t("fd.col.patient"),
                    render: (r) =>
                      r.appointment ? (
                        <span>
                          <span dir="auto">{r.appointment.patient_name}</span> · <bdi>{r.appointment.mrn}</bdi>
                        </span>
                      ) : (
                        <span className="muted">{t("fd.none")}</span>
                      ),
                  },
                  { key: "appt", header: t("fd.col.status"), render: (r) => (r.appointment ? <ApptBadge status={r.appointment.status} /> : "") },
                  {
                    key: "actions",
                    header: t("fd.col.actions"),
                    render: (r) => {
                      const a = r.appointment;
                      if (!a && r.status === "open") {
                        return (
                          <Button variant="secondary" aria-pressed={chosen?.slot_id === r.slot_id} onClick={() => choose(r)} aria-label={t("fd.book.chooseLabel", { when: fmtTime(r.starts_at, lang), provider: r.provider_name })}>
                            {t("fd.book.choose")}
                          </Button>
                        );
                      }
                      if (!a || a.status !== "booked") return null;
                      return (
                        <div className="stack">
                          <div className="row">
                            {confirmCancel === a.id ? (
                              <>
                                <Button variant="secondary" loading={busy} onClick={() => act(() => cancelFor(token, a.id), "fd.result.cancelled")}>
                                  {t("fd.schedule.cancelYes")}
                                </Button>
                                <Button variant="ghost" onClick={() => setConfirmCancel(null)}>
                                  {t("fd.schedule.cancelNo")}
                                </Button>
                              </>
                            ) : (
                              <Button variant="secondary" onClick={() => setConfirmCancel(a.id)} aria-label={t("fd.schedule.cancelLabel", { name: a.patient_name })}>
                                {t("fd.schedule.cancel")}
                              </Button>
                            )}
                            <Button variant="secondary" loading={busy} onClick={() => act(() => noShow(token, a.id), "fd.result.noShow")} aria-label={t("fd.schedule.noShowLabel", { name: a.patient_name })}>
                              {t("fd.schedule.noShow")}
                            </Button>
                            <Button variant="secondary" aria-expanded={moving === a.id} onClick={() => setMoving(moving === a.id ? null : a.id)} aria-label={t("fd.schedule.rescheduleLabel", { name: a.patient_name })}>
                              {t("fd.schedule.reschedule")}
                            </Button>
                          </div>
                          {moving === a.id && <OpenSlotPicker initialDate={date} exclude={r.slot_id} busy={busy} onPick={(sid) => act(() => rescheduleFor(token, a.id, sid), "fd.result.rescheduled")} />}
                        </div>
                      );
                    },
                  },
                ]}
              />
            </section>
          );
        })
      )}
    </div>
  );
}
