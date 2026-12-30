import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { ApiError } from "../../api/http";
import {
  askQa,
  getQaRecord,
  openQaPatient,
  searchQaPatients,
  type QaCitation,
  type QaErrorCode,
  type QaFinal,
  type QaOpenResult,
  type QaPatientHit,
  type QaRecord,
} from "../../api/qa";
import { fmtDay } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { Button } from "../../components/Button";
import { TextArea, TextInput } from "../../components/Field";
import { StatusBadge } from "../../components/StatusBadge";
import { ErrorText, staffErrorKey, useStaffToken } from "../frontdesk/shared";

// Clinician Q&A over ONE patient's approved records (Phase 11). The answer is an AI draft for a
// clinician, never for a patient (rule 1). Every claim links to its source record (rule 4), and
// the page never shows one patient's answer or record under another patient: changing patient
// aborts the stream and clears the question, the answer and the source panel.

const QA_ERROR: Record<QaErrorCode, MessageKey> = {
  llm_unavailable: "qa.error.llm_unavailable",
  search_unavailable: "qa.error.search_unavailable",
  patient_not_open: "qa.error.patient_not_open",
  bad_request: "qa.error.bad_request",
  internal: "qa.error.internal",
};

function httpErrKey(err: unknown): MessageKey {
  if (err instanceof ApiError && err.status === 404) return "qa.error.patientNotFound";
  if (err instanceof ApiError && err.status === 403) return "qa.error.forbidden";
  return staffErrorKey(err);
}

type Phase = "idle" | "streaming" | "done";

interface SourceState {
  citation: QaCitation;
  record: QaRecord | null;
  error: MessageKey | null;
}

function PatientPicker({ onOpened }: { onOpened: (o: QaOpenResult) => void }) {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<QaPatientHit[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [opening, setOpening] = useState<string | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);

  const search = useCallback(
    async (text: string) => {
      setBusy(true);
      setError(null);
      try {
        setHits(await searchQaPatients(token, text.trim()));
      } catch (err) {
        setHits(null);
        setError(httpErrKey(err));
      } finally {
        setBusy(false);
      }
    },
    [token],
  );

  useEffect(() => {
    void search("");
  }, [search]);

  useEffect(() => {
    // Shown again after "Change patient": put focus at the start of the picker.
    if (document.activeElement === document.body) headingRef.current?.focus();
  }, []);

  async function open(p: QaPatientHit) {
    setOpening(p.id);
    setError(null);
    try {
      onOpened(await openQaPatient(token, p.id));
    } catch (err) {
      setError(httpErrKey(err));
    } finally {
      setOpening(null);
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    void search(q);
  }

  return (
    <section className="card stack" aria-labelledby="qa-picker-h" data-testid="qa-picker">
      <h2 id="qa-picker-h" ref={headingRef} tabIndex={-1}>
        {t("qa.picker.title")}
      </h2>
      <form className="row search-row" onSubmit={submit} noValidate role="search">
        <TextInput label={t("qa.picker.label")} hint={t("qa.picker.hint")} kind="search" value={q} onChange={(e) => setQ(e.target.value)} />
        <Button type="submit" variant="secondary" loading={busy}>
          {t("qa.picker.search")}
        </Button>
      </form>
      <ErrorText k={error} />
      {hits && hits.length === 0 && <p className="muted">{t("qa.picker.none")}</p>}
      {hits && hits.length > 0 && (
        <ul className="hit-list" aria-label={t("qa.picker.results")}>
          {hits.map((p) => (
            <li key={p.id}>
              <button
                type="button"
                className="hit"
                onClick={() => void open(p)}
                disabled={opening !== null}
                aria-busy={opening === p.id || undefined}
                data-testid="qa-hit"
              >
                <span dir="auto" className="hit__name">{p.name}</span>
                <span className="muted">
                  <bdi>{p.mrn}</bdi> · <bdi>{fmtDay(p.date_of_birth, lang)}</bdi>
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

function SelectedPatient({ opened, onChange }: { opened: QaOpenResult; onChange: () => void }) {
  const { t } = useI18n();
  return (
    <section className="card stack qa-patient" aria-labelledby="qa-patient-h" data-testid="qa-selected">
      <div className="row page-head">
        <h2 id="qa-patient-h" className="qa-patient__name">
          <span className="visually-hidden">{t("qa.patient.label")} </span>
          <span dir="auto">{opened.patient.name}</span>
        </h2>
        <Button variant="secondary" onClick={onChange}>
          {t("qa.patient.change")}
        </Button>
      </div>
      <dl className="kv">
        <div className="kv__row">
          <dt>{t("qa.patient.mrn")}</dt>
          <dd><bdi>{opened.patient.mrn}</bdi></dd>
        </div>
        <div className="kv__row">
          <dt>{t("qa.patient.records")}</dt>
          <dd>{opened.records}</dd>
        </div>
      </dl>
      {opened.search === "keyword_only" && (
        <p className="note" data-testid="qa-keyword-only">
          <span aria-hidden="true">ℹ </span>
          {t("qa.patient.keywordOnly")}
        </p>
      )}
      {opened.notices.length > 0 && (
        <ul className="qa-notices" aria-label={t("qa.patient.notices")}>
          {opened.notices.map((n, i) => (
            <li key={i} dir="auto">{n}</li>
          ))}
        </ul>
      )}
    </section>
  );
}

function Answer({ final, onCitation }: { final: QaFinal; onCitation: (c: QaCitation, el: HTMLButtonElement) => void }) {
  const { t } = useI18n();
  if (final.not_in_record) {
    return (
      <div className="qa-nir" data-testid="qa-not-in-record">
        <p className="qa-nir__title">
          <span aria-hidden="true">∅ </span>
          {t("qa.notInRecord.title")}
        </p>
        <p className="qa-nir__body">{t("qa.notInRecord.body")}</p>
      </div>
    );
  }
  return (
    <div className="stack" data-testid="qa-final">
      {final.claims.length > 0 ? (
        <ul className="qa-claims">
          {final.claims.map((c, i) => (
            <li key={i} className={`qa-claim ${c.supported ? "" : "qa-claim--unsupported"}`} data-testid="qa-claim" data-supported={c.supported}>
              <span dir="auto" className="qa-claim__text">{c.text}</span>
              {!c.supported && (
                <span className="badge badge--warning qa-claim__flag" data-testid="qa-unsupported">
                  <span className="badge__icon" aria-hidden="true">⚠</span>
                  <span className="badge__text">{t("qa.claim.unsupported")}</span>
                </span>
              )}
              {c.citations.length > 0 && (
                <span className="qa-chips">
                  {c.citations.map((cit, j) => (
                    <button
                      key={`${cit.table}/${cit.record_id}/${j}`}
                      type="button"
                      className="citation-chip qa-chip"
                      aria-label={t("qa.citation.open", { label: cit.label })}
                      onClick={(e) => onCitation(cit, e.currentTarget)}
                      data-testid="qa-citation"
                    >
                      <span aria-hidden="true">⧉</span> <bdi>{cit.label}</bdi>
                    </button>
                  ))}
                </span>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <p dir="auto" className="qa-answer-text">{final.answer}</p>
      )}
      {final.removed_citations > 0 && (
        <p className="note" data-testid="qa-removed">
          {t("qa.removedCitations", { n: final.removed_citations })}
        </p>
      )}
      {final.flags.length > 0 && (
        <p className="muted" data-testid="qa-flags">
          {t("qa.flags")} <code>{final.flags.join(", ")}</code>
        </p>
      )}
    </div>
  );
}

function SourcePanel({ source, onClose }: { source: SourceState; onClose: () => void }) {
  const { t, lang } = useI18n();
  const headingRef = useRef<HTMLHeadingElement>(null);
  const r = source.record;

  useEffect(() => {
    headingRef.current?.focus();
  }, [source.citation, r]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <aside className="card stack qa-source" aria-labelledby="qa-source-h" data-testid="qa-source">
      <div className="row page-head">
        <h2 id="qa-source-h" ref={headingRef} tabIndex={-1}>
          <span className="visually-hidden">{t("qa.source.title")}: </span>
          <span dir="auto">{r ? r.title : source.citation.label}</span>
        </h2>
        <Button variant="ghost" onClick={onClose}>
          {t("qa.source.close")}
        </Button>
      </div>
      {!r && !source.error && <p className="muted">{t("qa.source.fetching")}</p>}
      <ErrorText k={source.error} />
      {r && (
        <>
          <dl className="kv">
            <div className="kv__row">
              <dt>{t("qa.source.date")}</dt>
              <dd><bdi>{r.date ? fmtDay(r.date.slice(0, 10), lang) : "—"}</bdi></dd>
            </div>
            <div className="kv__row">
              <dt>{t("qa.source.type")}</dt>
              <dd><code>{r.table}</code></dd>
            </div>
            {Object.entries(r.fields).map(([k, v]) => (
              <div className="kv__row" key={k}>
                <dt><bdi>{k}</bdi></dt>
                <dd dir="auto">{v}</dd>
              </div>
            ))}
          </dl>
          {r.text && (
            <div className="stack-tight qa-source__text-wrap">
              <h3>{t("qa.source.text")}</h3>
              <p dir="auto" className="qa-source__text" data-testid="qa-source-text">{r.text}</p>
            </div>
          )}
        </>
      )}
    </aside>
  );
}

export function QaPage() {
  const { t } = useI18n();
  const token = useStaffToken();
  const [opened, setOpened] = useState<QaOpenResult | null>(null);
  const [question, setQuestion] = useState("");
  const [questionErr, setQuestionErr] = useState<string | undefined>();
  const [phase, setPhase] = useState<Phase>("idle");
  const [draft, setDraft] = useState("");
  const [final, setFinal] = useState<QaFinal | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [source, setSource] = useState<SourceState | null>(null);
  // Every patient change or new question bumps the generation; late results from an older
  // generation are dropped, so nothing from one patient can appear under another.
  const gen = useRef(0);
  const abort = useRef<AbortController | null>(null);
  const chip = useRef<HTMLButtonElement | null>(null);

  useEffect(() => () => abort.current?.abort(), []);

  const resetAnswer = useCallback(() => {
    gen.current += 1;
    abort.current?.abort();
    abort.current = null;
    setPhase("idle");
    setDraft("");
    setFinal(null);
    setError(null);
    setSource(null);
    chip.current = null;
  }, []);

  function changePatient() {
    resetAnswer();
    setQuestion("");
    setQuestionErr(undefined);
    setOpened(null);
  }

  function onOpened(o: QaOpenResult) {
    resetAnswer();
    setQuestion("");
    setOpened(o);
  }

  async function ask(e: FormEvent) {
    e.preventDefault();
    if (!opened || phase === "streaming") return;
    const q = question.trim();
    if (!q) {
      setQuestionErr(t("qa.question.empty"));
      return;
    }
    setQuestionErr(undefined);
    resetAnswer();
    const my = gen.current;
    const ctl = new AbortController();
    abort.current = ctl;
    setPhase("streaming");
    const mine = () => gen.current === my;
    try {
      await askQa(
        token,
        opened.patient.id,
        q,
        (ev) => {
          if (!mine()) return;
          if (ev.type === "token") setDraft((d) => d + ev.text);
          else if (ev.type === "final") {
            setFinal(ev.final);
            setDraft("");
            setPhase("done");
          } else {
            setDraft("");
            setError(QA_ERROR[ev.code]);
            setPhase("done");
          }
        },
        ctl.signal,
      );
    } catch (err) {
      if (!mine() || ctl.signal.aborted) return;
      setDraft("");
      setError(httpErrKey(err));
      setPhase("done");
    } finally {
      if (abort.current === ctl) abort.current = null;
    }
  }

  async function openCitation(c: QaCitation, el: HTMLButtonElement) {
    if (!opened) return;
    chip.current = el;
    const my = gen.current;
    setSource({ citation: c, record: null, error: null });
    try {
      const record = await getQaRecord(token, opened.patient.id, c.table, c.record_id);
      if (gen.current === my) setSource((s) => (s && s.citation === c ? { ...s, record } : s));
    } catch (err) {
      if (gen.current === my) setSource((s) => (s && s.citation === c ? { ...s, error: httpErrKey(err) } : s));
    }
  }

  const closeSource = useCallback(() => {
    setSource(null);
    const el = chip.current;
    if (el && el.isConnected) el.focus();
  }, []);

  const streaming = phase === "streaming";
  return (
    <div className="stack fd-page">
      <h1>{t("page.clinician.qa.title")}</h1>
      <p className="alert alert--info qa-disclosure" data-testid="qa-disclosure">
        <span className="alert__icon" aria-hidden="true">ℹ</span>
        <span className="alert__body">{t("qa.disclosure")}</span>
      </p>
      <div className={`qa-layout ${source ? "qa-layout--with-source" : ""}`}>
        <div className="stack qa-main">
          {opened ? <SelectedPatient opened={opened} onChange={changePatient} /> : <PatientPicker onOpened={onOpened} />}

          <form className="card stack" onSubmit={(e) => void ask(e)} noValidate aria-labelledby="qa-ask-h">
            <h2 id="qa-ask-h">{t("qa.question.title")}</h2>
            <TextArea
              label={t("qa.question.label")}
              hint={opened ? t("qa.question.hint") : t("qa.question.needPatient")}
              value={question}
              maxLength={1000}
              rows={3}
              disabled={!opened}
              onChange={(e) => setQuestion(e.target.value)}
              error={questionErr}
            />
            <div className="row">
              <Button type="submit" disabled={!opened || streaming} loading={streaming}>
                {t("qa.ask")}
              </Button>
            </div>
          </form>

          <section className="card stack" aria-labelledby="qa-answer-h" data-testid="qa-answer">
            <h2 id="qa-answer-h">{t("qa.answer.title")}</h2>
            <p role="status" aria-live="polite" className="qa-status" data-testid="qa-status">
              {streaming ? t("qa.status.checking") : final ? t("qa.status.ready") : ""}
            </p>
            {streaming && draft && (
              <div className="qa-draft" data-testid="qa-draft">
                <StatusBadge kind="aiDraft" />
                <p dir="auto" className="qa-draft__text">{draft}</p>
              </div>
            )}
            <ErrorText k={error} />
            {final && <Answer final={final} onCitation={(c, el) => void openCitation(c, el)} />}
            {!streaming && !final && !error && <p className="empty-state">{t("qa.answer.empty")}</p>}
          </section>
        </div>
        {source && <SourcePanel source={source} onClose={closeSource} />}
      </div>
    </div>
  );
}
