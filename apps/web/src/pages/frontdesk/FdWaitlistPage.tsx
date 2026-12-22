import { useCallback, useEffect, useState, type FormEvent } from "react";
import { addWaitlist, getWaitlist, removeFromWaitlist } from "../../api/frontdesk";
import { getProviders, getSpecialties } from "../../api/patient";
import type { PatientHit, Provider, StaffWaitlistEntry, WaitlistRemoveResult } from "../../api/types";
import { addDays, fmtDateTime, fmtDay, todayLocal } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { AlertBanner } from "../../components/AlertBanner";
import { Button } from "../../components/Button";
import { Select, TextInput } from "../../components/Field";
import { Table } from "../../components/Table";
import { useSpecialtyLabel } from "../../patient/SlotFinder";
import { WAITLIST_STATUS_KEY } from "../book/WaitlistPage";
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
  const [removing, setRemoving] = useState<StaffWaitlistEntry | null>(null);
  const [reason, setReason] = useState("");
  const [reasonErr, setReasonErr] = useState<string | undefined>();
  const [removed, setRemoved] = useState<WaitlistRemoveResult | null>(null);

  const load = useCallback(async () => {
    try {
      setRows(await getWaitlist(token));
    } catch (err) {
      setRows([]);
      setError(staffErrorKey(err));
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
    if (!removing) return;
    if (reason.trim().length < 3) {
      setReasonErr(t("fd.waitlist.removeReasonError"));
      return;
    }
    setBusy(true);
    setError(null);
    setRemoved(null);
    try {
      setRemoved(await removeFromWaitlist(token, removing.id, reason.trim()));
      setRemoving(null);
      setReason("");
      setReasonErr(undefined);
      await load();
    } catch (err) {
      setError(staffErrorKey(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="stack fd-page">
      <h1>{t("fd.waitlist.title")}</h1>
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
      {removing && (
        <section className="card stack" aria-labelledby="fd-wl-remove-h" data-testid="wl-remove-form">
          <h2 id="fd-wl-remove-h" dir="auto">
            {t("fd.waitlist.removeTitle", { name: removing.patient_name })}
          </h2>
          <form className="stack" onSubmit={remove} noValidate>
            <TextInput label={t("fd.waitlist.removeReason")} value={reason} maxLength={500} error={reasonErr} required onChange={(e) => setReason(e.target.value)} />
            <div className="row">
              <Button type="submit" loading={busy}>
                {t("fd.waitlist.removeConfirm")}
              </Button>
              <Button
                type="button"
                variant="secondary"
                onClick={() => {
                  setRemoving(null);
                  setReason("");
                  setReasonErr(undefined);
                }}
              >
                {t("fd.waitlist.removeCancel")}
              </Button>
            </div>
          </form>
        </section>
      )}
      {rows === null ? (
        <p className="muted" role="status">
          {t("common.loading")}
        </p>
      ) : rows.length === 0 ? (
        <p className="empty-state">{t("waitlist.none")}</p>
      ) : (
        <Table
          caption={t("fd.waitlist.title")}
          rows={rows}
          rowKey={(r) => r.id}
          columns={[
            { key: "patient", header: t("fd.col.patient"), render: (r) => <span dir="auto">{r.patient_name}</span> },
            { key: "mrn", header: t("fd.col.mrn"), render: (r) => <bdi>{r.mrn}</bdi> },
            { key: "priority", header: t("fd.col.priority"), render: (r) => <UrgencyBadge level={r.priority} /> },
            { key: "what", header: t("waitlist.col.what"), render: (r) => <span dir="auto">{r.provider_name ?? specialtyLabel(r.specialty)}</span> },
            { key: "window", header: t("waitlist.col.window"), render: (r) => <bdi>{t("waitlist.window", { from: fmtDay(r.earliest, lang), to: fmtDay(r.latest, lang) })}</bdi> },
            { key: "status", header: t("waitlist.col.status"), render: (r) => t(WAITLIST_STATUS_KEY[r.status] ?? "waitlist.status.waiting") },
            { key: "expiry", header: t("fd.col.offerExpiry"), render: (r) => (r.offer ? <bdi>{fmtDateTime(r.offer.expires_at, lang)}</bdi> : <span className="muted">{t("fd.none")}</span>) },
            {
              key: "remove",
              header: t("fd.waitlist.remove"),
              render: (r) => (
                <Button
                  variant="secondary"
                  data-testid={`wl-remove-${r.id}`}
                  aria-label={t("fd.waitlist.removeTitle", { name: r.patient_name })}
                  onClick={() => {
                    setRemoving(r);
                    setRemoved(null);
                    setReason("");
                    setReasonErr(undefined);
                  }}
                >
                  {t("fd.waitlist.remove")}
                </Button>
              ),
            },
          ]}
        />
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
