import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from "react";
import { addWaitlist, getWaitlist, removeFromWaitlist } from "../../api/frontdesk";
import { getProviders, getSpecialties } from "../../api/patient";
import type { PatientHit, Provider, StaffWaitlistEntry, WaitlistRemoveResult } from "../../api/types";
import { addDays, fmtDateTime, fmtDay, fmtDayShort, todayLocal } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { AlertBanner } from "../../components/AlertBanner";
import { WaitBadge } from "../../components/StateBadges";
import { Button } from "../../components/Button";
import { Loading } from "../../components/Loading";
import { Select, TextInput } from "../../components/Field";
import { Icon } from "../../components/Icon";
import { RecordList } from "../../components/RecordList";
import { Facts, SlideOver } from "../../components/SlideOver";
import { Group, groupBy, useList } from "../../components/useList";
import { When } from "../../components/When";
import { useSpecialtyLabel } from "../../patient/SlotFinder";
import { ErrorText, PatientSearch, UrgencyBadge, staffErrorKey, useStaffToken } from "./shared";

// Front-desk waitlist (GET /frontdesk/waitlist, in offer order), "add a patient" and "remove"
// (POST /frontdesk/waitlist/{id}/remove: reason required, staff-only, never sent to the patient;
// a pending offer passes to the next person; the patient gets the approved SMS).
export function FdWaitlistPage() {
  const { t, lang } = useI18n();
  const specialtyLabel = useSpecialtyLabel();
  const token = useStaffToken();
  const [rows, setRows] = useState<StaffWaitlistEntry[] | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [patient, setPatient] = useState<PatientHit | null>(null);
  const [specialties, setSpecialties] = useState<string[]>([]);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [specialty, setSpecialty] = useState("");
  const [providerId, setProviderId] = useState("");
  const [earliest, setEarliest] = useState(todayLocal());
  const [latest, setLatest] = useState(addDays(todayLocal(), 14));
  const [formErr, setFormErr] = useState<{ patient?: string; what?: string; latest?: string }>({});
  const [added, setAdded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  const [removing, setRemoving] = useState(false);
  const [reason, setReason] = useState("");
  const [reasonErr, setReasonErr] = useState<string | undefined>();
  const [removed, setRemoved] = useState<WaitlistRemoveResult | null>(null);
  const [loading, setLoading] = useState(false);
  const open = rows?.find((r) => r.id === openId) ?? null;
  const what = (r: StaffWaitlistEntry) => r.provider_name ?? specialtyLabel(r.specialty);

  /** Opens one entry's details (with the removal form), or closes them. */
  function show(r: StaffWaitlistEntry | null, remove = false) {
    setOpenId(r?.id ?? null);
    setRemoving(remove);
    setReason("");
    setReasonErr(undefined);
    if (r) setRemoved(null);
  }

  const { shown, toolbar, nothing } = useList(rows, {
    text: (r) => `${r.patient_name} ${r.mrn} ${what(r)}`,
    searchLabel: t("fd.waitlist.search"),
    filters: [
      { key: "status", label: t("waitlist.col.status"), get: (r) => r.status, name: (v) => t(`waitlist.status.${v}` as MessageKey) },
      { key: "priority", label: t("fd.col.priority"), get: (r) => r.priority, name: (v) => t(`urgency.${v}` as MessageKey) },
      { key: "what", label: t("waitlist.col.what"), get: what, name: (v) => v },
    ],
    sorts: [
      { key: "offer", label: t("sort.offerOrder") },
      { key: "earliest", label: t("sort.earliestDay"), cmp: (a, b) => a.earliest.localeCompare(b.earliest) },
      { key: "name", label: t("sort.name"), cmp: (a, b) => a.patient_name.localeCompare(b.patient_name) },
    ],
  });

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setRows(await getWaitlist(token));
      setError(null);
    } catch (err) {
      setRows([]);
      setError(staffErrorKey(err));
    } finally {
      setLoading(false);
    }
  }, [token]);

  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    getSpecialties().then(setSpecialties, () => setSpecialties([]));
  }, []);
  useEffect(() => {
    getProviders(specialty || undefined).then(setProviders, () => setProviders([]));
  }, [specialty]);

  async function add(e: FormEvent) {
    e.preventDefault();
    const errs: typeof formErr = {};
    if (!patient) errs.patient = t("fd.waitlist.error.patient");
    if (!specialty && !providerId) errs.what = t("waitlist.error.what");
    if (!earliest || !latest || latest < earliest) errs.latest = t("waitlist.error.dates");
    setFormErr(errs);
    if (errs.patient || errs.what || errs.latest || !patient) return;
    setBusy(true);
    setError(null);
    setAdded(false);
    try {
      await addWaitlist(token, { patient_id: patient.id, ...(providerId ? { provider_id: providerId } : { specialty }), earliest, latest });
      setAdded(true);
      await load();
    } catch (err) {
      setError(staffErrorKey(err));
    } finally {
      setBusy(false);
    }
  }

  async function remove(e: FormEvent) {
    e.preventDefault();
    if (!open) return;
    if (reason.trim().length < 3) {
      setReasonErr(t("fd.waitlist.removeReasonError"));
      return;
    }
    setBusy(true);
    setError(null);
    setRemoved(null);
    try {
      setRemoved(await removeFromWaitlist(token, open.id, reason.trim()));
      show(null);
      await load();
    } catch (err) {
      setError(staffErrorKey(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack fd-page">
      <div className="row page-head">
        <h1>{t("fd.waitlist.title")}</h1>
        <Button variant="secondary" icon={<Icon name="refresh" />} loading={loading} onClick={() => void load()}>
          {t("fd.refresh")}
        </Button>
      </div>
      <p className="muted">{t("fd.waitlist.intro")}</p>
      <ErrorText k={error} />
      {removed && (
        <div data-testid="wl-removed">
          {removed.patient_notified ? (
            <AlertBanner kind="info" title={t("fd.waitlist.removed")}>
              {removed.offer_withdrawn ? t("fd.waitlist.removedOfferPassed") : null}
            </AlertBanner>
          ) : (
            <AlertBanner kind="warning" title={t("fd.waitlist.removedNotNotified")}>
              {removed.offer_withdrawn ? t("fd.waitlist.removedOfferPassed") : null}
            </AlertBanner>
          )}
        </div>
      )}
      {toolbar}
      {open && (
        <SlideOver key={open.id} title={<span dir="auto">{open.patient_name}</span>} onClose={() => show(null)} testId="wl-detail">
          <Facts
            rows={[
              [t("fd.col.mrn"), <bdi className="nowrap">{open.mrn}</bdi>],
              [t("fd.col.priority"), <UrgencyBadge level={open.priority} />],
              [t("waitlist.col.status"), <WaitBadge status={open.status} />],
              [t("waitlist.col.what"), <span dir="auto">{what(open)}</span>],
              [t("waitlist.col.window"), <bdi>{t("waitlist.window", { from: fmtDay(open.earliest, lang), to: fmtDay(open.latest, lang) })}</bdi>],
              [t("waitlist.detail.added"), <bdi>{fmtDateTime(open.created_at, lang)}</bdi>],
              ...(open.offer
                ? ([
                    [t("waitlist.detail.offered"), <><bdi>{fmtDateTime(open.offer.starts_at, lang)}</bdi> · <span dir="auto">{open.offer.provider_name}</span></>],
                    [t("fd.col.offerExpiry"), <bdi>{fmtDateTime(open.offer.expires_at, lang)}</bdi>],
                  ] as [string, ReactNode][])
                : []),
            ]}
          />
          {removing ? (
            <form className="stack" onSubmit={remove} noValidate data-testid="wl-remove-form" aria-label={t("fd.waitlist.removeTitle", { name: open.patient_name })}>
              <TextInput label={t("fd.waitlist.removeReason")} value={reason} maxLength={500} error={reasonErr} required onChange={(e) => setReason(e.target.value)} />
              <div className="row">
                <Button type="submit" loading={busy}>
                  {t("fd.waitlist.removeConfirm")}
                </Button>
                <Button type="button" variant="secondary" onClick={() => show(open)}>
                  {t("fd.waitlist.removeCancel")}
                </Button>
              </div>
            </form>
          ) : (
            <div className="row">
              <Button variant="secondary" onClick={() => show(open, true)}>
                {t("fd.waitlist.removeConfirm")}
              </Button>
            </div>
          )}
        </SlideOver>
      )}
      {rows === null ? (
        <Loading />
      ) : rows.length === 0 ? (
        <p className="empty-state">{t("waitlist.none")}</p>
      ) : shown.length === 0 ? (
        nothing
      ) : (
        groupBy(shown, what).map(([name, list]) => (
          <Group key={name} title={<span dir="auto">{name}</span>} n={list.length}>
            <RecordList
              caption={`${t("fd.waitlist.title")}: ${name}`}
              rows={list}
              rowKey={(r) => r.id}
              onOpen={(r) => show(r)}
              selected={openId}
              columns={[
                { key: "patient", line: 1, header: t("fd.col.patient"), render: (r) => <span dir="auto">{r.patient_name}</span> },
                { key: "priority", line: 1, header: t("fd.col.priority"), render: (r) => <UrgencyBadge level={r.priority} /> },
                { key: "status", line: 1, header: t("waitlist.col.status"), render: (r) => <WaitBadge status={r.status} /> },
                { key: "mrn", line: 2, header: t("fd.col.mrn"), render: (r) => <bdi className="nowrap">{r.mrn}</bdi> },
                {
                  key: "window",
                  line: 2,
                  header: t("waitlist.col.window"),
                  render: (r) => (
                    <>
                      <bdi className="nowrap">{fmtDayShort(r.earliest, lang)}</bdi> – <bdi className="nowrap">{fmtDayShort(r.latest, lang)}</bdi>
                    </>
                  ),
                },
                { key: "expiry", line: 2, header: t("fd.col.offerExpiry"), render: (r) => (r.offer ? <>{t("fd.col.offerExpiry")}: <When at={r.offer.expires_at} /></> : null) },
                {
                  key: "remove",
                  line: "end",
                  header: t("fd.waitlist.remove"),
                  render: (r) => (
                    <Button variant="secondary" data-testid={`wl-remove-${r.id}`} aria-label={t("fd.waitlist.removeTitle", { name: r.patient_name })} onClick={() => show(r, true)}>
                      {t("fd.waitlist.remove")}
                    </Button>
                  ),
                },
              ]}
            />
          </Group>
        ))
      )}

      <section className="card stack" aria-labelledby="fd-wl-add-h">
        <h2 id="fd-wl-add-h">{t("fd.waitlist.add")}</h2>
        {added && <AlertBanner kind="info" title={t("fd.waitlist.added")} />}
        <PatientSearch selected={patient} onSelect={setPatient} />
        {formErr.patient && <ErrorText k="fd.waitlist.error.patient" />}
        <form className="stack" onSubmit={add} noValidate>
          <div className="finder-fields">
            <Select
              label={t("book.find.specialty")}
              value={specialty}
              error={formErr.what}
              onChange={(e) => {
                setSpecialty(e.target.value);
                setProviderId("");
              }}
              options={[{ value: "", label: t("book.find.anySpecialty") }, ...specialties.map((s) => ({ value: s, label: specialtyLabel(s) }))]}
            />
            <Select
              label={t("waitlist.join.provider")}
              value={providerId}
              onChange={(e) => setProviderId(e.target.value)}
              options={[{ value: "", label: t("book.find.anyProvider") }, ...providers.map((p) => ({ value: p.id, label: p.display_name }))]}
            />
            <TextInput label={t("waitlist.join.earliest")} kind="date" value={earliest} onChange={(e) => setEarliest(e.target.value)} />
            <TextInput label={t("waitlist.join.latest")} kind="date" value={latest} onChange={(e) => setLatest(e.target.value)} error={formErr.latest} />
          </div>
          <div className="row">
            <Button type="submit" loading={busy}>
              {t("fd.waitlist.submit")}
            </Button>
          </div>
        </form>
      </section>
    </div>
  );
}
