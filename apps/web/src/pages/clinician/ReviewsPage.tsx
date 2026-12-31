import { useCallback, useEffect, useState } from "react";
import { ApiError } from "../../api/http";
import {
  approveSummaryText,
  draftSummary,
  editSummaryText,
  getReviewQueue,
  getSummaryCandidates,
  rejectSummaryText,
  type ApproveResult,
  type AvsCheck,
  type AvsText,
  type PreviousRejected,
  type ReviewItem,
  type SummaryCandidate,
} from "../../api/reviews";
import { useAuth } from "../../auth/AuthProvider";
import { fmtDateTime, fmtDay, textLang } from "../../format";
import { CliniciansOnly } from "../CliniciansOnly";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { AlertBanner } from "../../components/AlertBanner";
import { Button } from "../../components/Button";
import { Icon } from "../../components/Icon";
import { TextArea } from "../../components/Field";
import { StatusBadge, type BadgeKind } from "../../components/StatusBadge";
import { staffErrorKey, useStaffToken } from "../frontdesk/shared";
import "./reviews.css";

// Clinician review queue (ADR 0007, ADR 0034; rule 3). An AI draft never takes effect until a
// clinician approves it, one language at a time. The server enforces this (state per language,
// approver + timestamp, audited) and re-runs the deterministic checks and guard B on every draft
// and edit; this page only mirrors it: approve is offered only for a saved draft whose check passed.

const STATE_BADGE: Record<AvsText["state"], BadgeKind> = { draft: "aiDraft", approved: "approved", rejected: "rejected" };
const LANG_LABEL: Record<AvsText["language"], MessageKey> = { en: "reviews.lang.en", ur: "reviews.lang.ur" };

function draftErrKey(err: unknown): MessageKey {
  if (err instanceof ApiError) {
    if (err.status === 409 && err.detail === "summary_exists") return "reviews.error.summaryExists";
    if (err.status === 409 && err.detail === "no_approved_note") return "reviews.error.noApprovedNote";
    if (err.status === 409 && err.detail === "encounter_open") return "reviews.error.encounterOpen";
    if (err.status === 503) return "reviews.error.draftingUnavailable";
    if (err.status === 502) return "reviews.error.draftUnparseable";
  }
  return staffErrorKey(err);
}

/** The human explanation of a blocked check (reason codes first, then the kind of block). */
function blockKey(reason: string | null, kind: string | null): MessageKey {
  if (reason === "avs.safety_net_not_approved") return "reviews.block.safetyNet";
  if (reason === "avs.empty") return "reviews.block.empty";
  if (kind === "clinical") return "reviews.block.clinical";
  if (kind === "unavailable") return "reviews.block.unavailable";
  return "reviews.block.other";
}

function textErrKey(err: unknown): MessageKey {
  if (err instanceof ApiError && err.status === 409) {
    if (err.detail === "not_draft") return "reviews.error.notDraft";
    if (err.detail === "identical_to_rejected") return "reviews.identical.confirmNeeded";
    if (err.detail === "check_blocked") {
      const i = err.info ?? {};
      return blockKey(typeof i.reason_code === "string" ? i.reason_code : null, typeof i.block_kind === "string" ? i.block_kind : null);
    }
  }
  return staffErrorKey(err);
}

function Banner({ k }: { k: MessageKey | null }) {
  const { t } = useI18n();
  if (!k) return null;
  return (
    <div role="alert">
      <AlertBanner kind="warning">{t(k)}</AlertBanner>
    </div>
  );
}

function CheckStatus({ check }: { check: AvsCheck }) {
  const { t } = useI18n();
  const codes = [...new Set([check.reason_code, ...check.codes].filter((c): c is string => Boolean(c)))];
  if (check.result === "pass") {
    return (
      <p className="review-check review-check--pass" data-testid="review-check" data-result="pass">
        <span aria-hidden="true">✓</span> {t("reviews.check.pass")}
      </p>
    );
  }
  return (
    <div className="review-check review-check--block" data-testid="review-check" data-result={check.result ?? "none"}>
      {check.result === "block" ? (
        <>
          <StatusBadge kind="blocked" />
          <p>{t(blockKey(check.reason_code, check.block_kind))}</p>
        </>
      ) : (
        <p>{t("reviews.check.none")}</p>
      )}
      {codes.length > 0 && (
        <p className="muted review-codes" data-testid="review-codes">
          {t("reviews.check.codes")} <code>{codes.join(", ")}</code>
        </p>
      )}
    </div>
  );
}

// D-2 (ADR 0039 §2): what changed since this visit's rejected text, and a clear warning when the
// new draft is word-for-word the text that was rejected.
function PreviousRejection({ prev, lang }: { prev: PreviousRejected; lang: AvsText["language"] }) {
  const { t } = useI18n();
  const dir = lang === "ur" ? "rtl" : "ltr";
  return (
    <div className="stack review-prev" data-testid="review-prev">
      {prev.identical ? (
        <div role="alert" data-testid="review-identical">
          <AlertBanner kind="warning">{t("reviews.identical.warning")}</AlertBanner>
        </div>
      ) : (
        <p className="muted">{t("reviews.changes.title")}</p>
      )}
      {prev.rejection_reason && (
        <p className="muted">
          {t("reviews.changes.reason")} <span dir="auto">{prev.rejection_reason}</span>
        </p>
      )}
      {!prev.identical && prev.changes.length > 0 && (
        <ul className="review-diff" dir={dir} lang={lang} data-testid="review-diff">
          {prev.changes.map((c, i) => (
            <li key={i} className={c.op === "+" ? "review-diff__add" : "review-diff__del"} data-op={c.op}>
              <span className="visually-hidden">{c.op === "+" ? t("reviews.changes.added") : t("reviews.changes.removed")}</span>
              {c.op === "-" ? <del>{c.line}</del> : <ins>{c.line}</ins>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function LanguagePanel({ text, onItem }: { text: AvsText; onItem: (item: ReviewItem) => void }) {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const [body, setBody] = useState(text.body);
  const [busy, setBusy] = useState<"save" | "approve" | "reject" | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [saved, setSaved] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [reasonErr, setReasonErr] = useState<string | undefined>();
  const [approved, setApproved] = useState<ApproveResult | null>(null);
  const [confirmSame, setConfirmSame] = useState(false);
  const identical = Boolean(text.previous_rejected?.identical);

  useEffect(() => setBody(text.body), [text.body]);

  const langName = t(LANG_LABEL[text.language]);
  const isDraft = text.state === "draft";
  const dirty = body !== text.body;
  const canApprove = isDraft && text.check.result === "pass" && !dirty && body.trim() !== "" && (!identical || confirmSame);
  const urdu = text.language === "ur";

  async function run<T>(kind: "save" | "approve" | "reject", fn: () => Promise<T>, done: (r: T) => void) {
    setBusy(kind);
    setError(null);
    setSaved(false);
    try {
      done(await fn());
    } catch (err) {
      setError(textErrKey(err));
    } finally {
      setBusy(null);
    }
  }

  function reject() {
    if (reason.trim().length < 3) {
      setReasonErr(t("reviews.reject.reasonShort"));
      return;
    }
    setReasonErr(undefined);
    void run("reject", () => rejectSummaryText(token, text.id, reason.trim()), (item) => {
      setRejecting(false);
      onItem(item);
    });
  }

  const hid = `review-lang-${text.id}`;
  return (
    <section className="review-lang stack" aria-labelledby={hid} data-testid={`review-lang-${text.language}`}>
      <div className="row review-lang__head">
        <h4 id={hid}>{langName}</h4>
        <StatusBadge kind={STATE_BADGE[text.state]} />
        {text.edited && <span className="muted">{t("reviews.edited")}</span>}
      </div>
      <CheckStatus check={text.check} />
      {isDraft && text.previous_rejected && <PreviousRejection prev={text.previous_rejected} lang={text.language} />}
      {isDraft ? (
        <TextArea
          label={t("reviews.text.label", { language: langName })}
          value={body}
          rows={10}
          dir={urdu ? "rtl" : "ltr"}
          lang={text.language}
          className="review-text"
          onChange={(e) => {
            setBody(e.target.value);
            setSaved(false);
          }}
        />
      ) : (
        <div className="review-body" dir={urdu ? "rtl" : "ltr"} lang={text.language} data-testid="review-body">
          {text.body}
        </div>
      )}
      {text.state === "approved" && text.approved_by_name && (
        <p className="muted" data-testid="review-approved-by">
          {t("reviews.approvedBy", { name: text.approved_by_name, when: text.approved_at ? fmtDateTime(text.approved_at, lang) : "" })}
        </p>
      )}
      {text.state === "rejected" && text.rejection_reason && (
        <p className="muted">
          {t("reviews.rejectedReason")} <span dir="auto">{text.rejection_reason}</span>
        </p>
      )}
      {saved && (
        <p className="saved-note" role="status">
          {t("reviews.saved")}
        </p>
      )}
      {approved && (
        <div className="note" role="status" data-testid="review-approve-result">
          <p>{approved.delivered ? t("reviews.approve.delivered") : t("reviews.approve.notDelivered")}</p>
          <p>{approved.sms.sent ? t("reviews.approve.smsSent") : t("reviews.approve.smsNotSent", { code: approved.sms.reason_code ?? "—" })}</p>
        </div>
      )}
      <Banner k={error} />
      {isDraft && (
        <div className="row">
          <Button
            variant="secondary"
            disabled={!dirty}
            loading={busy === "save"}
            aria-label={t("reviews.save.aria", { language: langName })}
            onClick={() =>
              void run("save", () => editSummaryText(token, text.id, body), (item) => {
                setSaved(true);
                onItem(item);
              })
            }
          >
            {t("reviews.save")}
          </Button>
          <Button
            disabled={!canApprove}
            loading={busy === "approve"}
            onClick={() =>
              void run("approve", () => approveSummaryText(token, text.id, identical && confirmSame), (r) => {
                setApproved(r);
                onItem(r.item);
              })
            }
          >
            {t("reviews.approve", { language: langName })}
          </Button>
          <Button variant="ghost" aria-expanded={rejecting} aria-label={t("reviews.reject.aria", { language: langName })} onClick={() => setRejecting(!rejecting)}>
            {t("reviews.reject")}
          </Button>
        </div>
      )}
      {isDraft && identical && (
        <label className="check-row">
          <input type="checkbox" checked={confirmSame} onChange={(e) => setConfirmSame(e.target.checked)} data-testid="review-confirm-same" />
          {t("reviews.identical.confirm", { language: langName })}
        </label>
      )}
      {isDraft && dirty && <p className="muted">{t("reviews.unsaved")}</p>}
      {isDraft && rejecting && (
        <div className="stack review-reject">
          <TextArea
            label={t("reviews.reject.reason", { language: langName })}
            value={reason}
            maxLength={500}
            rows={2}
            onChange={(e) => setReason(e.target.value)}
            error={reasonErr}
          />
          <div className="row">
            <Button variant="secondary" loading={busy === "reject"} onClick={reject}>
              {t("reviews.reject.confirm", { language: langName })}
            </Button>
          </div>
        </div>
      )}
    </section>
  );
}

function ReviewCard({ item, onItem }: { item: ReviewItem; onItem: (item: ReviewItem) => void }) {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const [again, setAgain] = useState(false);
  const [againErr, setAgainErr] = useState<MessageKey | null>(null);
  const rejected = item.texts.some((x) => x.state === "rejected");
  const anyDraft = item.texts.some((x) => x.state === "draft");
  async function draftAgain() {
    setAgain(true);
    setAgainErr(null);
    try {
      onItem(await draftSummary(token, item.encounter_id));
    } catch (err) {
      setAgainErr(draftErrKey(err));
    } finally {
      setAgain(false);
    }
  }
  const texts = [...item.texts].sort((a, b) => (a.language === b.language ? 0 : a.language === "en" ? -1 : 1));
  const hid = `review-${item.summary_id}-h`;
  return (
    <section className="card stack" aria-labelledby={hid} data-testid="review-item">
      <div className="row review-head">
        <h3 id={hid}>
          <span dir="auto">{item.patient_name}</span> · <bdi>{item.mrn}</bdi>
        </h3>
        <StatusBadge kind="aiDraft" />
      </div>
      <p>
        {t("reviews.kind.avs")} · <bdi>{fmtDay(item.visit_date, lang)}</bdi> · <span dir="auto">{item.clinician_name}</span>
      </p>
      <p className="muted review-model">
        {t("reviews.model", { model: item.model_id, prompt: item.prompt_version })}
      </p>
      {item.dropped_steps > 0 && (
        <p className="muted" data-testid="review-dropped">
          {t("reviews.dropped", { n: item.dropped_steps })}
        </p>
      )}
      <div className="review-grid">
        <section className="review-source stack" tabIndex={0} aria-labelledby={`${hid}-src`}>
          <h4 id={`${hid}-src`}>{t("reviews.source")}</h4>
          <div className="review-body" dir="auto" lang={textLang(item.source_note.body)} data-testid="review-source">
            {item.source_note.body}
          </div>
        </section>
        <div className="stack">
          {texts.map((tx) => (
            <LanguagePanel key={tx.id} text={tx} onItem={onItem} />
          ))}
        </div>
      </div>
      {rejected && !anyDraft && (
        <div className="stack" data-testid="review-draft-again">
          <p className="muted">{t("reviews.again.help")}</p>
          <div className="row">
            <Button variant="secondary" loading={again} onClick={() => void draftAgain()}>
              {t("reviews.again")}
            </Button>
          </div>
          <Banner k={againErr} />
        </div>
      )}
    </section>
  );
}

function CandidateRow({ c, onDrafted }: { c: SummaryCandidate; onDrafted: (item: ReviewItem) => void }) {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<MessageKey | null>(null);

  async function draft() {
    setBusy(true);
    setError(null);
    try {
      onDrafted(await draftSummary(token, c.encounter_id));
    } catch (err) {
      setError(draftErrKey(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <li className="card stack" data-testid="review-candidate">
      <div className="row review-head">
        <p>
          <strong dir="auto">{c.patient_name}</strong> · <bdi>{c.mrn}</bdi> · <bdi>{fmtDay(c.visit_date, lang)}</bdi> ·{" "}
          <span dir="auto">{c.clinician_name}</span>
        </p>
        <Button variant="secondary" loading={busy} aria-label={t(c.redraft ? "reviews.again.aria" : "reviews.draft.aria", { name: c.patient_name })} onClick={() => void draft()}>
          {c.redraft ? t("reviews.again") : t("reviews.draft")}
        </Button>
      </div>
      {c.redraft && <p className="muted">{t("reviews.again.help")}</p>}
      <Banner k={error} />
    </li>
  );
}

export function ReviewsPage() {
  const { user } = useAuth();
  // D-3: only clinicians use the review queue (the API refuses others). No request is made.
  if (user && user.role !== "clinician") return <CliniciansOnly />;
  return <ReviewQueue />;
}

function ReviewQueue() {
  const { t } = useI18n();
  const token = useStaffToken();
  const [candidates, setCandidates] = useState<SummaryCandidate[] | null>(null);
  const [items, setItems] = useState<ReviewItem[] | null>(null);
  const [candErr, setCandErr] = useState<MessageKey | null>(null);
  const [queueErr, setQueueErr] = useState<MessageKey | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setBusy(true);
    const [c, q] = await Promise.allSettled([getSummaryCandidates(token), getReviewQueue(token)]);
    if (c.status === "fulfilled") {
      setCandidates(c.value);
      setCandErr(null);
    } else {
      setCandidates([]);
      setCandErr(staffErrorKey(c.reason));
    }
    if (q.status === "fulfilled") {
      setItems(q.value.items);
      setQueueErr(null);
    } else {
      setItems([]);
      setQueueErr(staffErrorKey(q.reason));
    }
    setBusy(false);
  }, [token]);

  useEffect(() => {
    void load();
  }, [load]);

  // A decision updates the card in place (so the result stays visible); Refresh drops finished items.
  const replace = (item: ReviewItem) =>
    setItems((prev) => {
      const list = prev ?? [];
      return list.some((i) => i.summary_id === item.summary_id)
        ? list.map((i) => (i.summary_id === item.summary_id ? item : i))
        : [item, ...list];
    });

  return (
    <div className="stack fd-page">
      <div className="row page-head">
        <h1>{t("page.clinician.reviews.title")}</h1>
        <Button variant="secondary" icon={<Icon name="refresh" />} loading={busy} onClick={() => void load()}>
          {t("fd.refresh")}
        </Button>
      </div>
      <p className="muted">{t("page.clinician.reviews.body")}</p>

      <section className="stack" aria-labelledby="reviews-cand-h" data-testid="review-candidates">
        <h2 id="reviews-cand-h">{t("reviews.candidates.title")}</h2>
        <Banner k={candErr} />
        {candidates !== null && candidates.length === 0 && !candErr && <p className="empty-state">{t("reviews.candidates.empty")}</p>}
        {candidates && candidates.length > 0 && (
          <ul className="appt-list">
            {candidates.map((c) => (
              <CandidateRow
                key={c.encounter_id}
                c={c}
                onDrafted={(item) => {
                  setCandidates((prev) => (prev ?? []).filter((x) => x.encounter_id !== c.encounter_id));
                  replace(item);
                }}
              />
            ))}
          </ul>
        )}
      </section>

      <section className="stack" aria-labelledby="reviews-queue-h" data-testid="review-queue">
        <h2 id="reviews-queue-h">{t("reviews.queue.title")}</h2>
        <Banner k={queueErr} />
        {items !== null && items.length === 0 && !queueErr && <p className="empty-state">{t("reviews.queue.empty")}</p>}
        {items?.map((it) => (
          <ReviewCard key={it.summary_id} item={it} onItem={replace} />
        ))}
      </section>
    </div>
  );
}
