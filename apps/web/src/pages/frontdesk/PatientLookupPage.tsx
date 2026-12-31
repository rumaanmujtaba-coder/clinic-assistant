import { useCallback, useEffect, useState, type FormEvent } from "react";
import { useLocation } from "react-router";
import { getPatientLookup, lookupPatients } from "../../api/frontdesk";
import type { LookupHit, LookupView } from "../../api/types";
import { fmtDateTime, fmtDay } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { Button } from "../../components/Button";
import { TextInput } from "../../components/Field";
import { RecordList } from "../../components/RecordList";
import { Facts, SlideOver } from "../../components/SlideOver";
import { useList } from "../../components/useList";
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

  const { shown, toolbar, nothing } = useList(hits, {
    text: (h) => `${h.name} ${h.mrn} ${h.phone ?? ""}`,
    searchLabel: t("fd.lookup.narrow"),
    sorts: [
      { key: "server", label: t("sort.found") },
      { key: "name", label: t("sort.name"), cmp: (a, b) => a.name.localeCompare(b.name) },
    ],
  });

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
      {view && (
        <SlideOver key={view.id} title={<span dir="auto">{view.name}</span>} onClose={() => setView(null)} testId="lookup-view">
          {/* ADR 0037 (amends ADR 0030 §8): only a NURSE-CONFIRMED triage level is ever shown here */}
          <Facts
            rows={[
              [t("fd.lookup.mrn"), <bdi dir="ltr" className="nowrap">{view.mrn}</bdi>],
              [t("fd.cb.phone"), view.phone ? <bdi dir="ltr" className="nowrap">{view.phone}</bdi> : t("fd.none")],
              [t("fd.lookup.language"), langLabel(view.preferred_language)],
              [
                t("fd.lookup.triage"),
                <span data-testid="lookup-triage">
                  {view.triage ? (
                    <>
                      <TriageBadge level={view.triage.level} confirmed /> <bdi>{fmtDateTime(view.triage.confirmed_at, lang)}</bdi>
                    </>
                  ) : (
                    t("fd.lookup.noTriage")
                  )}
                </span>,
              ],
            ]}
          />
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
        </SlideOver>
      )}
      {hits !== null && hits.length > 1 && (
        <>
          {toolbar}
          {shown.length === 0 ? (
            nothing
          ) : (
            <RecordList
              caption={t("fd.lookup.results")}
              rows={shown}
              rowKey={(h) => h.id}
              onOpen={(h) => void open(h.id)}
              selected={view?.id}
              columns={[
                { key: "name", line: 1, header: t("fd.col.patient"), render: (h) => <span dir="auto">{h.name}</span> },
                { key: "mrn", line: 2, header: t("fd.lookup.mrn"), render: (h) => <bdi dir="ltr" className="nowrap">{h.mrn}</bdi> },
                { key: "phone", line: 2, header: t("fd.cb.phone"), render: (h) => (h.phone ? <bdi dir="ltr" className="nowrap">{h.phone}</bdi> : t("fd.cb.noPhone")) },
                {
                  key: "open",
                  line: "end",
                  header: t("fd.col.actions"),
                  render: (h) => (
                    <Button variant="secondary" aria-label={t("fd.lookup.openLabel", { name: h.name })} onClick={() => void open(h.id)}>
                      {t("esc.view")}
                    </Button>
                  ),
                },
              ]}
            />
          )}
        </>
      )}
    </div>
  );
}
