import { useCallback, useEffect, useRef, useState } from "react";
import { bookFor, cancelFor, getSchedule, noShow, rescheduleFor } from "../../api/frontdesk";
import type { BookingResult, PatientHit, ScheduleSlot } from "../../api/types";
import { addDays, fmtDateTime, fmtDayShort, fmtTime, todayLocal } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { AlertBanner } from "../../components/AlertBanner";
import { Icon, SpecialtyIcon } from "../../components/Icon";
import { Button } from "../../components/Button";
import { Loading } from "../../components/Loading";
import { Select, TextInput } from "../../components/Field";
import { Facts, SlideOver } from "../../components/SlideOver";
import { Segmented } from "../../components/Segmented";
import { StatRow } from "../../components/StatRow";
import { groupBy, useList } from "../../components/useList";
import { useSpecialtyLabel } from "../../patient/SlotFinder";
import { ApptBadge } from "../../components/StateBadges";
import { ErrorText, PatientSearch, staffErrorKey, useStaffToken } from "./shared";

const SLOT_STATUS_KEY: Record<ScheduleSlot["status"], MessageKey> = {
  open: "fd.slot.open",
  held: "fd.slot.held",
  booked: "fd.slot.booked",
  blocked: "fd.slot.blocked",
};

type Row = ScheduleSlot & { day: string; provider_id: string; provider_name: string; specialty: string };
const DAY = /^\d{4}-\d{2}-\d{2}$/;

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

/** The seven days (Monday to Sunday) of the week `day` is in. */
export function weekOf(day: string): string[] {
  const back = (new Date(`${day}T00:00:00Z`).getUTCDay() + 6) % 7;
  return Array.from({ length: 7 }, (_, i) => addDays(day, i - back));
}

// Schedule: a day as time tiles per doctor, or a week as seven columns of booked appointments
// (one read per day: the API serves one day at a time). An open time is chosen for "Book for a
// patient"; a booked one opens its details, with cancel / no-show / reschedule.
export function SchedulePage() {
  const { t, lang } = useI18n();
  const specialtyLabel = useSpecialtyLabel();
  const token = useStaffToken();
  const [date, setDate] = useState(todayLocal());
  const [mode, setMode] = useState<"day" | "week">("day");
  const [rows, setRows] = useState<Row[] | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [notice, setNotice] = useState<{ title: MessageKey; r: BookingResult } | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);
  const [step, setStep] = useState<"cancel" | "move" | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(false);
  const [patient, setPatient] = useState<PatientHit | null>(null);
  const [chosen, setChosen] = useState<Row | null>(null);
  const bookRef = useRef<HTMLHeadingElement>(null);
  const latest = useRef(0); // a late answer for another day never replaces a newer one
  const valid = DAY.test(date);
  const days = !valid ? [] : mode === "day" ? [date] : weekOf(date);
  const range = days.join();

  const load = useCallback(async () => {
    if (!range) return;
    const mine = ++latest.current;
    setLoading(true);
    try {
      const got = await Promise.all(
        range.split(",").map(async (day) =>
          (await getSchedule(token, day)).flatMap((p): Row[] =>
            p.slots.map((s) => ({ ...s, day, provider_id: p.provider_id, provider_name: p.provider_name, specialty: p.specialty })),
          ),
        ),
      );
      if (mine === latest.current) setRows(got.flat());
    } catch (err) {
      if (mine !== latest.current) return;
      setRows([]);
      setError(staffErrorKey(err));
    } finally {
      if (mine === latest.current) setLoading(false);
    }
  }, [token, range]);

  useEffect(() => {
    setRows(null);
    setChosen(null);
    setOpenId(null);
    setError(null);
    void load();
  }, [load]);

  async function act(fn: () => Promise<BookingResult>, title: MessageKey) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const r = await fn();
      setNotice({ title, r });
      show(null);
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
  function show(row: Row | null) {
    setOpenId(row?.slot_id ?? null);
    setStep(null);
  }
  function openDay(day: string) {
    setDate(day);
    setMode("day");
  }

  const booked = (r: Row) => r.appointment?.status === "booked";
  const free = (r: Row) => r.status === "open";
  const missed = (r: Row) => r.appointment?.status === "no_show";
  const seen = (r: Row) => r.appointment?.status === "completed";
  const count = (f: (r: Row) => boolean) => (rows ?? []).filter(f).length;
  const { shown, toolbar, nothing, pick } = useList(rows, {
    quick: { booked, free, missed, seen },
    text: (r) => `${r.provider_name} ${r.appointment ? `${r.appointment.patient_name} ${r.appointment.mrn}` : ""}`,
    searchLabel: t("fd.schedule.search"),
    filters: [
      { key: "doctor", label: t("fd.schedule.doctor"), get: (r) => r.provider_name, name: (v) => v },
      { key: "specialty", label: t("fd.schedule.specialty"), get: (r) => r.specialty, name: specialtyLabel },
      { key: "status", label: t("fd.col.slot"), get: (r) => r.status, name: (v) => t(SLOT_STATUS_KEY[v as Row["status"]] ?? "fd.slot.blocked") },
    ],
  });
  const open = rows?.find((r) => r.slot_id === openId && r.appointment) ?? null;
  const appt = open?.appointment ?? null;
  const stepDays = mode === "day" ? 1 : 7;
  const times = (r: Row) => `${fmtTime(r.starts_at, lang)}–${fmtTime(r.ends_at, lang)}`;

  return (
    <div className="stack fd-page">
      <div className="row page-head">
        <h1>{t("fd.schedule.title")}</h1>
        <Button variant="secondary" icon={<Icon name="refresh" />} loading={loading} onClick={() => void load()}>
          {t("fd.refresh")}
        </Button>
      </div>
      <div className="row sched-nav">
        <Segmented label={t("fd.schedule.viewLabel")} value={mode} onChange={setMode} options={(["day", "week"] as const).map((m) => ({ value: m, label: t(`fd.schedule.view.${m}`) }))} />
        <TextInput label={t("fd.schedule.date")} kind="date" value={date} onChange={(e) => setDate(e.target.value)} />
        <div className="row">
          <button type="button" className="icon-btn" disabled={!valid} aria-label={t(`fd.schedule.prev.${mode}`)} title={t(`fd.schedule.prev.${mode}`)} onClick={() => setDate(addDays(date, -stepDays))}>
            <Icon name="prev" mirror />
          </button>
          <Button variant="secondary" onClick={() => setDate(todayLocal())}>
            {t("day.today")}
          </Button>
          <button type="button" className="icon-btn" disabled={!valid} aria-label={t(`fd.schedule.next.${mode}`)} title={t(`fd.schedule.next.${mode}`)} onClick={() => setDate(addDays(date, stepDays))}>
            <Icon name="next" mirror />
          </button>
        </div>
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

      {rows && rows.length > 0 && (
        <StatRow
          label={t("stats.label")}
          items={[
            { key: "booked", icon: "appointments", label: t("appt.status.booked"), n: count(booked), ...pick("booked") },
            { key: "free", icon: "addDay", label: t("stats.free"), n: count(free), ...pick("free") },
            { key: "seen", icon: "done", label: t("appt.status.completed"), n: count(seen), ...pick("seen") },
            { key: "missed", icon: "person", label: t("appt.status.no_show"), n: count(missed), ...pick("missed") },
          ]}
        />
      )}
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

      {toolbar}
      {open && appt && (
        <SlideOver key={open.slot_id} title={<span dir="auto">{appt.patient_name}</span>} onClose={() => show(null)} testId="appt-detail">
          <Facts
            rows={[
              [t("fd.col.mrn"), <bdi className="nowrap">{appt.mrn}</bdi>],
              [t("fd.col.time"), <bdi>{fmtDateTime(open.starts_at, lang)}</bdi>],
              [t("fd.schedule.doctor"), <><span dir="auto">{open.provider_name}</span> · {specialtyLabel(open.specialty)}</>],
              [t("fd.col.status"), <ApptBadge status={appt.status} />],
            ]}
          />
          {/* what went wrong with an action started here, next to its buttons too */}
          {step !== null && <ErrorText k={error} />}
          {appt.status === "booked" && (
            <>
              <div className="row">
                {step === "cancel" ? (
                  <>
                    <Button loading={busy} onClick={() => act(() => cancelFor(token, appt.id), "fd.result.cancelled")}>
                      {t("fd.schedule.cancelYes")}
                    </Button>
                    <Button variant="ghost" onClick={() => setStep(null)}>
                      {t("fd.schedule.cancelNo")}
                    </Button>
                  </>
                ) : (
                  <>
                    <Button aria-expanded={step === "move"} onClick={() => setStep(step === "move" ? null : "move")} aria-label={t("fd.schedule.rescheduleLabel", { name: appt.patient_name })}>
                      {t("fd.schedule.reschedule")}
                    </Button>
                    <Button variant="secondary" loading={busy} onClick={() => act(() => noShow(token, appt.id), "fd.result.noShow")} aria-label={t("fd.schedule.noShowLabel", { name: appt.patient_name })}>
                      {t("fd.schedule.noShow")}
                    </Button>
                    <Button variant="secondary" onClick={() => setStep("cancel")} aria-label={t("fd.schedule.cancelLabel", { name: appt.patient_name })}>
                      {t("fd.schedule.cancel")}
                    </Button>
                  </>
                )}
              </div>
              {step === "move" && <OpenSlotPicker initialDate={open.day} exclude={open.slot_id} busy={busy} onPick={(sid) => act(() => rescheduleFor(token, appt.id, sid), "fd.result.rescheduled")} />}
            </>
          )}
        </SlideOver>
      )}

      {!valid ? null : rows === null ? (
        <Loading />
      ) : rows.length === 0 ? (
        <p className="empty-state">{t(mode === "day" ? "fd.schedule.empty" : "fd.schedule.emptyWeek")}</p>
      ) : shown.length === 0 ? (
        nothing
      ) : mode === "day" ? (
        groupBy(shown, (r) => r.provider_id).map(([id, slots]) => (
          <section key={id} className="card stack" aria-labelledby={`prov-${id}`}>
            <h2 id={`prov-${id}`} className="with-icon">
              <SpecialtyIcon code={slots[0].specialty} />
              <span dir="auto">{slots[0].provider_name}</span> <span className="muted">· {specialtyLabel(slots[0].specialty)}</span>
            </h2>
            <ul className="slots" aria-label={t("fd.schedule.caption", { provider: slots[0].provider_name })}>
              {slots.map((r) => (
                <li key={r.slot_id}>
                  {r.appointment ? (
                    <button type="button" className="slot-tile slot-tile--booked" aria-expanded={openId === r.slot_id} onClick={() => show(r)}>
                      <bdi className="slot-tile__time">{times(r)}</bdi>
                      <span dir="auto" className="slot-tile__name">{r.appointment.patient_name}</span>
                      <ApptBadge status={r.appointment.status} />
                    </button>
                  ) : r.status === "open" ? (
                    <button type="button" className="slot-tile slot-tile--open" aria-pressed={chosen?.slot_id === r.slot_id} onClick={() => choose(r)} aria-label={t("fd.book.chooseLabel", { when: `${times(r)} ${t("fd.slot.open")}`, provider: r.provider_name })}>
                      <bdi className="slot-tile__time">{times(r)}</bdi>{" "}
                      <span>{t("fd.slot.open")}</span>
                    </button>
                  ) : (
                    <div className="slot-tile">
                      <bdi className="slot-tile__time">{times(r)}</bdi>
                      <span>{t(SLOT_STATUS_KEY[r.status] ?? "fd.slot.blocked")}</span>
                    </div>
                  )}
                </li>
              ))}
            </ul>
          </section>
        ))
      ) : (
        <div className="week">
          {days.map((day) => {
            const all = shown.filter((r) => r.day === day);
            const booked = all.filter((r) => r.appointment).sort((a, b) => a.starts_at.localeCompare(b.starts_at));
            return (
              <section key={day} className="week__day" aria-labelledby={`wk-${day}`} data-testid="week-day">
                <h2 id={`wk-${day}`}>
                  <button type="button" className="week__open" aria-current={day === todayLocal() ? "date" : undefined} title={t("fd.schedule.openDay")} onClick={() => openDay(day)}>
                    <bdi>{fmtDayShort(day, lang)}</bdi>
                  </button>
                </h2>
                <p className="muted">{t("fd.schedule.dayCounts", { booked: booked.length, open: all.filter((r) => r.status === "open").length })}</p>
                {booked.length > 0 && (
                  <ul className="slots slots--week">
                    {booked.map((r) => (
                      <li key={r.slot_id}>
                        <button type="button" className="slot-tile slot-tile--booked" aria-expanded={openId === r.slot_id} onClick={() => show(r)}>
                          <bdi className="slot-tile__time">{fmtTime(r.starts_at, lang)}</bdi>
                          <span dir="auto" className="slot-tile__name">{r.appointment!.patient_name}</span>
                          <span dir="auto" className="slot-tile__sub">{r.provider_name}</span>
                          {r.appointment!.status !== "booked" && <ApptBadge status={r.appointment!.status} />}
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            );
          })}
        </div>
      )}
    </div>
  );
}
