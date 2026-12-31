import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { acceptOffer, declineOffer, getProviders, getSpecialties, joinWaitlist, listWaitlist } from "../../api/patient";
import type { PatientBookingResult, Provider, WaitlistEntry } from "../../api/types";
import { addDays, fmtDateTime, fmtDay, todayLocal } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { WaitBadge } from "../../components/StateBadges";
import { AlertBanner } from "../../components/AlertBanner";
import { Button } from "../../components/Button";
import { StatRow } from "../../components/StatRow";
import { Loading } from "../../components/Loading";
import { Select, TextInput } from "../../components/Field";
import { Table } from "../../components/Table";
import { BookingResultView } from "../../patient/BookingResultView";
import { OfferCountdown } from "../../patient/OfferCountdown";
import { isSessionEnded, patientErrorKey } from "../../patient/errors";
import { leaveWaitlist } from "../../api/chat";
import { usePatientSession } from "../../patient/PatientSession";
import { useSpecialtyLabel } from "../../patient/SlotFinder";
import { VerifyIdentity } from "../../patient/VerifyIdentity";

// /book/waitlist: join (specialty or provider, date window), own entries, and live offers with
// Accept / Decline buttons (accepting is a button in a verified session only).
export function WaitlistPage() {
  const { t, lang } = useI18n();
  const specialtyLabel = useSpecialtyLabel();
  const { token, clear } = usePatientSession();
  const [entries, setEntries] = useState<WaitlistEntry[] | null>(null);
  const [specialties, setSpecialties] = useState<string[]>([]);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [specialty, setSpecialty] = useState("");
  const [providerId, setProviderId] = useState("");
  const [earliest, setEarliest] = useState(todayLocal());
  const [latest, setLatest] = useState(addDays(todayLocal(), 14));
  const [formErr, setFormErr] = useState<{ what?: string; latest?: string; earliest?: string }>({});
  const [joined, setJoined] = useState(false);
  const [result, setResult] = useState<PatientBookingResult | null>(null);
  const [declined, setDeclined] = useState(false);
  const [left, setLeft] = useState(false);
  const [error, setError] = useState<MessageKey | null>(null);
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
      setEntries(await listWaitlist(token));
    } catch (err) {
      setEntries([]);
      fail(err);
    }
  }, [token, fail]);

  useEffect(() => {
    setEntries(null);
    void load();
  }, [load]);
  useEffect(() => {
    getSpecialties().then(setSpecialties, () => setSpecialties([]));
  }, []);
  useEffect(() => {
    getProviders(specialty || undefined).then(setProviders, () => setProviders([]));
  }, [specialty]);
  useEffect(() => {
    if (result) resultRef.current?.focus();
  }, [result]);

  async function leave(waitlistId: string) {
    if (!token) return;
    setBusy(true);
    setError(null);
    setLeft(false);
    try {
      setEntries(await leaveWaitlist(token, waitlistId));
      setLeft(true);
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  async function join(e: FormEvent) {
    e.preventDefault();
    if (!token) return;
    const errs: typeof formErr = {};
    if (!specialty && !providerId) errs.what = t("waitlist.error.what");
    if (!earliest) errs.earliest = t("waitlist.error.dates");
    if (!latest || (earliest && latest < earliest)) errs.latest = t("waitlist.error.dates");
    setFormErr(errs);
    if (errs.what || errs.latest || errs.earliest) return;
    setBusy(true);
    setError(null);
    setJoined(false);
    try {
      await joinWaitlist(token, providerId ? { provider_id: providerId, earliest, latest } : { specialty, earliest, latest });
      setJoined(true);
      await load();
    } catch (err) {
      fail(err);
    } finally {
      setBusy(false);
    }
  }

  async function respond(offerId: string, accept: boolean) {
    if (!token) return;
    setBusy(true);
    setError(null);
    setResult(null);
    setDeclined(false);
    try {
      if (accept) setResult(await acceptOffer(token, offerId));
      else {
        await declineOffer(token, offerId);
        setDeclined(true);
      }
      await load();
    } catch (err) {
      fail(err);
      await load();
    } finally {
      setBusy(false);
    }
  }

  const offers = (entries ?? []).filter((e) => e.offer && e.status === "offered");
  const what = (e: WaitlistEntry) => e.provider_name ?? specialtyLabel(e.specialty) ?? "";

  return (
    <div className="stack">
      <h1>{t("waitlist.title")}</h1>
      <p className="muted">{t("waitlist.intro")}</p>
      {result && (
        <div ref={resultRef} tabIndex={-1}>
          <BookingResultView result={result} kind="accepted" />
        </div>
      )}
      {declined && <AlertBanner kind="info" title={t("waitlist.declined")} />}
      {left && <AlertBanner kind="info" title={t("waitlist.left")} />}
      {error && (
        <div role="alert">
          <AlertBanner kind="warning" title={t("book.error.title")}>
            {t(error)}
          </AlertBanner>
        </div>
      )}
      {!token ? (
        <>
          <p className="muted">{t("waitlist.verifyFirst")}</p>
          <VerifyIdentity onVerified={() => setError(null)} />
        </>
      ) : (
        <>
          {entries && !error && entries.length > 0 && (
            <StatRow
              label={t("stats.label")}
              items={[
                { key: "waiting", icon: "hourglass", label: t("waitlist.status.waiting"), n: entries.filter((e) => e.status === "waiting").length },
                { key: "offers", icon: "calendar", label: t("waitlist.status.offered"), n: offers.length },
              ]}
            />
          )}
          {offers.map((e) => (
            <section key={e.offer!.id} className="card card--live stack offer" aria-labelledby={`offer-${e.offer!.id}`} data-testid="offer">
              <h2 id={`offer-${e.offer!.id}`}>{t("waitlist.offer.title")}</h2>
              <dl className="facts">
                <dt>{t("waitlist.offer.when")}</dt>
                <dd>
                  <bdi>{fmtDateTime(e.offer!.starts_at, lang)}</bdi>
                </dd>
                <dt>{t("waitlist.offer.provider")}</dt>
                <dd dir="auto">{e.offer!.provider_name}</dd>
                <dt>{t("waitlist.offer.expires")}</dt>
                <dd>
                  <bdi>{fmtDateTime(e.offer!.expires_at, lang)}</bdi>
                </dd>
              </dl>
              <OfferCountdown expiresAt={e.offer!.expires_at} />
              <div className="row">
                <Button patient loading={busy} onClick={() => respond(e.offer!.id, true)}>
                  {t("waitlist.offer.accept")}
                </Button>
                <Button variant="secondary" patient disabled={busy} onClick={() => respond(e.offer!.id, false)}>
                  {t("waitlist.offer.decline")}
                </Button>
              </div>
            </section>
          ))}

          <section className="card stack" aria-labelledby="wl-join-h">
            <h2 id="wl-join-h">{t("waitlist.join.title")}</h2>
            {joined && <AlertBanner kind="success" title={t("waitlist.joined")} />}
            <form className="stack" onSubmit={join} noValidate>
              <Select
                label={t("book.find.specialty")}
                className="input--patient"
                value={specialty}
                error={formErr.what}
                onChange={(ev) => {
                  setSpecialty(ev.target.value);
                  setProviderId("");
                }}
                options={[{ value: "", label: t("book.find.anySpecialty") }, ...specialties.map((s) => ({ value: s, label: specialtyLabel(s) }))]}
              />
              <Select
                label={t("waitlist.join.provider")}
                className="input--patient"
                value={providerId}
                onChange={(ev) => setProviderId(ev.target.value)}
                options={[{ value: "", label: t("book.find.anyProvider") }, ...providers.map((p) => ({ value: p.id, label: p.display_name }))]}
              />
              <div className="finder-fields">
                <TextInput label={t("waitlist.join.earliest")} kind="date" value={earliest} min={todayLocal()} onChange={(ev) => setEarliest(ev.target.value)} error={formErr.earliest} patient />
                <TextInput label={t("waitlist.join.latest")} kind="date" value={latest} min={earliest || todayLocal()} onChange={(ev) => setLatest(ev.target.value)} error={formErr.latest} patient />
              </div>
              <Button type="submit" patient loading={busy}>
                {t("waitlist.join.submit")}
              </Button>
            </form>
          </section>

          <section className="stack" aria-labelledby="wl-list-h">
            <h2 id="wl-list-h">{t("waitlist.mine")}</h2>
            {entries === null ? (
              <Loading />
            ) : entries.length === 0 ? (
              <p className="empty-state">{t("waitlist.none")}</p>
            ) : (
              <Table
                caption={t("waitlist.mine")}
                rows={entries}
                rowKey={(e) => e.id}
                columns={[
                  { key: "what", header: t("waitlist.col.what"), render: (e) => <span dir="auto">{what(e)}</span> },
                  {
                    key: "window",
                    header: t("waitlist.col.window"),
                    render: (e) => <bdi>{t("waitlist.window", { from: fmtDay(e.earliest, lang), to: fmtDay(e.latest, lang) })}</bdi>,
                  },
                  { key: "status", header: t("waitlist.col.status"), render: (e) => <WaitBadge status={e.status} /> },
                  {
                    key: "leave",
                    header: t("waitlist.col.actions"),
                    render: (e) =>
                      e.status === "waiting" || e.status === "offered" ? (
                        <Button variant="secondary" patient disabled={busy} onClick={() => void leave(e.id)}>
                          {t("waitlist.leave")}
                        </Button>
                      ) : null,
                  },
                ]}
              />
            )}
          </section>
        </>
      )}
    </div>
  );
}
