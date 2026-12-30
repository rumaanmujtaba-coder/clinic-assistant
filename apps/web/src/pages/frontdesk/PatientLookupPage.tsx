import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useLocation } from "react-router";
import { getPatientLookup, lookupPatients } from "../../api/frontdesk";
import type { LookupHit, LookupView } from "../../api/types";
import { fmtDateTime, fmtDay } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { Button } from "../../components/Button";
import { TextInput } from "../../components/Field";
import { Table } from "../../components/Table";
import { ErrorText, TriageBadge, staffErrorKey, useStaffToken } from "./shared";

// Patient lookup (ADR 0030 §8): small and read-only. Search by MRN, phone or name; contact
// details, upcoming appointments and open waitlist entries. No clinical data, except the latest
// NURSE-CONFIRMED triage level (ADR 0037, amends ADR 0030 §8). Every search and
// view is audited on the server. Opened from the Callback queue and Live queue with ?id= or ?q=.
export function PatientLookupPage() {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const { search } = useLocation();
  const params = new URLSearchParams(search);
  const [q, setQ] = useState(params.get("q") ?? "");
  const [hits, setHits] = useState<LookupHit[] | null>(null);
  const [view, setView] = useState<LookupView | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [busy, setBusy] = useState(false);

  const open = useCallback(
    async (id: string) => {
      try {
        setView(await getPatientLookup(token, id));
        setError(null);
      } catch (err) {
        setError(staffErrorKey(err));
      }
    },
    [token],
  );

  const find = useCallback(
    async (text: string) => {
      if (text.trim().length < 2) return;
      setBusy(true);
      try {
        const r = await lookupPatients(token, text.trim());
        setHits(r);
        setError(null);
        if (r.length === 1) void open(r[0].id);
      } catch (err) {
        setError(staffErrorKey(err));
      } finally {
        setBusy(false);
      }
    },
    [token, open],
  );

  const initialId = params.get("id");
  const initialQ = params.get("q");
  useEffect(() => {
    if (initialId) void open(initialId);
    else if (initialQ) void find(initialQ);
    // only on arrival from a queue link
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialId, initialQ]);

  function submit(e: FormEvent) {
    e.preventDefault();
    setView(null);
    void find(q);
  }

  const langLabel = (l: string) => t(l === "ur" ? "fd.cb.lang.ur" : "fd.cb.lang.en");

  return (
    <div className="stack fd-page">
      <h1>{t("page.frontdesk.lookup.title")}</h1>
      <p className="muted">{t("page.frontdesk.lookup.body")}</p>
      <form className="row search-row" onSubmit={submit} role="search">
        <TextInput label={t("fd.lookup.q")} hint={t("fd.lookup.hint")} value={q} maxLength={60} onChange={(e) => setQ(e.target.value)} data-testid="lookup-q" />
        <Button type="submit" loading={busy}>
          {t("fd.lookup.search")}
        </Button>
      </form>
      <ErrorText k={error} />
      {hits !== null && hits.length === 0 && <p className="empty-state">{t("fd.lookup.none")}</p>}
      {hits !== null && hits.length > 1 && (
        <Table
          caption={t("fd.lookup.results")}
          rows={hits}
          rowKey={(h) => h.id}
          columns={[
            {
              key: "name",
              header: t("fd.col.patient"),
              render: (h) => (
                <Button variant="secondary" onClick={() => void open(h.id)}>
                  <span dir="auto">{h.name}</span>
                </Button>
              ),
            },
            { key: "mrn", header: t("fd.lookup.mrn"), render: (h) => <bdi dir="ltr">{h.mrn}</bdi> },
            { key: "phone", header: t("fd.cb.phone"), render: (h) => (h.phone ? <bdi dir="ltr">{h.phone}</bdi> : t("fd.none")) },
          ]}
        />
      )}
      {view && (
        <section className="card stack" aria-labelledby="lookup-view-h" data-testid="lookup-view">
          <h2 id="lookup-view-h" dir="auto">
            {view.name}
          </h2>
          <dl className="facts">
            <dt>{t("fd.lookup.mrn")}</dt>
            <dd>
              <bdi dir="ltr">{view.mrn}</bdi>
            </dd>
            <dt>{t("fd.cb.phone")}</dt>
            <dd>{view.phone ? <bdi dir="ltr">{view.phone}</bdi> : t("fd.none")}</dd>
            <dt>{t("fd.lookup.language")}</dt>
            <dd>{langLabel(view.preferred_language)}</dd>
            {/* ADR 0037 (amends ADR 0030 §8): only a NURSE-CONFIRMED level is ever shown here */}
            <dt>{t("fd.lookup.triage")}</dt>
            <dd data-testid="lookup-triage">
              {view.triage ? (
                <>
                  <TriageBadge level={view.triage.level} confirmed /> <bdi>{fmtDateTime(view.triage.confirmed_at, lang)}</bdi>
                </>
              ) : (
                t("fd.lookup.noTriage")
              )}
            </dd>
          </dl>
          <h3>{t("fd.lookup.appointments")}</h3>
          {view.appointments.length === 0 ? (
            <p className="muted">{t("fd.lookup.noAppointments")}</p>
          ) : (
            <ul className="plain-list line-list">
              {view.appointments.map((a) => (
                <li key={a.id}>
                  <bdi>{fmtDateTime(a.starts_at, lang)}</bdi> · <span dir="auto">{a.provider_name}</span>
                </li>
              ))}
            </ul>
          )}
          <h3>{t("fd.lookup.waitlist")}</h3>
          {view.waitlist.length === 0 ? (
            <p className="muted">{t("fd.lookup.noWaitlist")}</p>
          ) : (
            <ul className="plain-list line-list">
              {view.waitlist.map((w) => (
                <li key={w.id}>
                  <span dir="auto">{w.provider_name ?? w.specialty ?? t("fd.none")}</span> · <bdi>{fmtDay(w.earliest, lang)}</bdi> – <bdi>{fmtDay(w.latest, lang)}</bdi>
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
    </div>
  );
}
