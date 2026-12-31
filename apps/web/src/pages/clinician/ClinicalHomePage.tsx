import { useCallback } from "react";
import { getClinicianEscalations } from "../../api/escalations";
import { getReviewQueue } from "../../api/reviews";
import { getTriageDrafts } from "../../api/triage";
import { useAuth } from "../../auth/AuthProvider";
import { Button } from "../../components/Button";
import { Icon } from "../../components/Icon";
import { StatusBadge } from "../../components/StatusBadge";
import { useLoad } from "../../components/useLoad";
import { Rows, Widget } from "../../components/Widget";
import { fmtDay } from "../../format";
import { useI18n } from "../../i18n/I18nProvider";
import { isRedFlag } from "../frontdesk/escalationGroups";
import { UrgencyBadge, useStaffToken } from "../frontdesk/shared";

const CLIN = "/staff/clinician";

// Clinician and nurse home. A nurse has no review queue and no "assigned to me" (D-3, ADR 0039 §3):
// they see all open escalations, and nothing clinician-only is requested.
export function ClinicalHomePage() {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const isClinician = useAuth().user?.role === "clinician";
  const getEsc = useCallback(() => getClinicianEscalations(token), [token]);
  const getReviews = useCallback(async () => (await getReviewQueue(token)).items, [token]);
  const triage = useLoad(useCallback(() => getTriageDrafts(token), [token]), 30_000);
  const esc = useLoad(getEsc, 15_000);
  const reviews = useLoad(isClinician ? getReviews : null, 60_000);

  const open = esc.data ?? [];
  const mine = open.filter((e) => e.assigned_to_me);
  const shown = isClinician ? mine : open;
  const flags = open.filter((e) => isRedFlag(e.severity));
  const who = (name: string | null | undefined) => <span className="grow" dir="auto">{name ?? t("fd.redflag.unverified")}</span>;

  return (
    <div className="stack fd-page">
      <div className="row page-head">
        <h1>{t("home.clinical.title")}</h1>
        <Button variant="secondary" icon={<Icon name="refresh" />} onClick={() => [triage, esc, reviews].forEach((l) => l.reload())}>
          {t("fd.refresh")}
        </Button>
      </div>
      <div className="bento">
        {isClinician && (
          <Widget to={`${CLIN}/escalations`} icon="flag" title={t("home.clinical.redFlags")} count={flags.length} state={esc.state} flag={flags.length > 0 && <StatusBadge kind="redFlag" />} empty={flags.length === 0 ? t("home.desk.redFlags.none") : undefined} testId="w-open">
            <Rows>
              {flags.slice(0, 3).map((e) => (
                <li key={e.id}>
                  {who(e.patient?.name)}
                  <UrgencyBadge level={e.severity} />
                </li>
              ))}
            </Rows>
          </Widget>
        )}
        <Widget
          to={isClinician ? `${CLIN}/escalations?assigned=me` : `${CLIN}/escalations`}
          icon={isClinician ? "person" : "flag"}
          title={t(isClinician ? "home.clinical.mine" : "home.clinical.escalations")}
          count={shown.length}
          state={esc.state}
          flag={!isClinician && flags.length > 0 && <StatusBadge kind="redFlag" />}
          empty={shown.length === 0 ? t(isClinician ? "esc.emptyMine" : "esc.empty") : undefined}
          testId="w-escalations"
        >
          <Rows>
            {shown.slice(0, 3).map((e) => (
              <li key={e.id}>
                {who(e.patient?.name)}
                <UrgencyBadge level={e.severity} />
              </li>
            ))}
          </Rows>
        </Widget>
        <Widget to={`${CLIN}/triage`} icon="triage" title={t("home.clinical.triage")} count={triage.data?.length} state={triage.state} empty={triage.data?.length === 0 ? t("triage.empty") : undefined} testId="w-triage">
          <Rows>
            {triage.data?.slice(0, 3).map((d) => (
              <li key={d.id}>
                {who(d.patient?.name)}
                <UrgencyBadge level={d.proposed} />
              </li>
            ))}
          </Rows>
        </Widget>
        {isClinician && (
          <Widget to={`${CLIN}/reviews`} icon="review" title={t("home.clinical.reviews")} count={reviews.data?.length} state={reviews.state} empty={reviews.data?.length === 0 ? t("reviews.queue.empty") : undefined} wide testId="w-reviews">
            <Rows>
              {reviews.data?.slice(0, 4).map((r) => (
                <li key={r.summary_id}>
                  {who(r.patient_name)}
                  <span className="muted"><bdi>{fmtDay(r.visit_date, lang)}</bdi></span>
                  <StatusBadge kind="aiDraft" />
                </li>
              ))}
            </Rows>
          </Widget>
        )}
        <Widget to={`${CLIN}/qa`} icon="record" title={t("nav.clinician.qa")}>
          <p className="muted">{t("home.clinical.qa")}</p>
        </Widget>
      </div>
    </div>
  );
}
