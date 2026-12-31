import { useCallback } from "react";
import { Link } from "react-router";
import { getClinicianEscalations } from "../../api/escalations";
import { getReviewQueue } from "../../api/reviews";
import { getTriageDrafts } from "../../api/triage";
import { useAuth } from "../../auth/AuthProvider";
import { Button } from "../../components/Button";
import { Icon } from "../../components/Icon";
import { RedFlagWidget } from "../../components/RedFlagWidget";
import { SeverityPill, StatusBadge } from "../../components/StatusBadge";
import { useLoad } from "../../components/useLoad";
import { Rows, Widget } from "../../components/Widget";
import { fmtDay } from "../../format";
import { useI18n } from "../../i18n/I18nProvider";
import { groupEscalations } from "../frontdesk/escalationGroups";
import { useStaffToken } from "../frontdesk/shared";

const CLIN = "/staff/clinician";

// Clinician and nurse home. A nurse has no review queue and no "assigned to me" (D-3, ADR 0039 §3):
// they see all open escalations, and nothing clinician-only is requested. Both see
// the open red flags in the first tile; "Take over" is a front-desk action, so it is not offered here.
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
  // One line per conversation (L-2), newest first.
  const flags = groupEscalations(open.map((e) => ({ ...e, patient: e.patient?.name ?? null })))
    .filter((g) => g.redFlag)
    .sort((a, b) => b.latestAt.localeCompare(a.latestAt));
  const assignee = (ids: string[]) => open.find((e) => ids.includes(e.id) && e.assignee)?.assignee?.name;
  const unassigned = open.filter((e) => !e.assignee);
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
        <RedFlagWidget
          state={esc.state}
          summary={t("home.flags.unassigned", { open: flags.length, n: flags.filter((g) => !assignee(g.ids)).length })}
          to={`${CLIN}/escalations`}
          goTo="home.flags.openEscalations"
          testId="w-open"
          flags={flags.map((g) => {
            const name = assignee(g.ids);
            return {
              key: g.key,
              severity: g.severity,
              codes: g.reasons,
              patient: g.patient,
              at: g.latestAt,
              state: name ? t("home.flags.assignedTo", { name }) : t("home.flags.notAssigned"),
              action: <Link className="btn btn--secondary btn--sm" aria-label={t("home.flags.view", { patient: g.patient ?? t("fd.redflag.unverified") })} to={`${CLIN}/escalations?open=${encodeURIComponent(g.ids[0])}`}>{t("esc.view")}</Link>,
            };
          })}
        />
        <Widget
          to={isClinician ? `${CLIN}/escalations?assigned=me` : `${CLIN}/escalations`}
          icon={isClinician ? "person" : "flag"}
          title={t(isClinician ? "home.clinical.mine" : "home.clinical.escalations")}
          count={shown.length}
          state={esc.state}
          empty={shown.length === 0 ? t(isClinician ? "esc.emptyMine" : "esc.empty") : undefined}
          testId="w-escalations"
        >
          <Rows>
            {shown.slice(0, 3).map((e) => (
              <li key={e.id}>
                {who(e.patient?.name)}
                <SeverityPill level={e.severity} escalation />
              </li>
            ))}
          </Rows>
        </Widget>
        <Widget to={`${CLIN}/escalations?show=unassigned`} icon="addPerson" title={t("stats.unassigned")} count={unassigned.length} state={esc.state} empty={unassigned.length === 0 ? t("home.clinical.unassigned.none") : undefined} testId="w-unassigned">
          <Rows>
            {unassigned.slice(0, 3).map((e) => (
              <li key={e.id}>
                {who(e.patient?.name)}
                <SeverityPill level={e.severity} escalation />
              </li>
            ))}
          </Rows>
        </Widget>
        <Widget to={`${CLIN}/triage`} icon="triage" title={t("home.clinical.triage")} count={triage.data?.length} state={triage.state} empty={triage.data?.length === 0 ? t("triage.empty") : undefined} testId="w-triage">
          <Rows>
            {triage.data?.slice(0, 3).map((d) => (
              <li key={d.id}>
                {who(d.patient?.name)}
                <SeverityPill level={d.proposed} />
              </li>
            ))}
          </Rows>
        </Widget>
        {isClinician && (
          <Widget to={`${CLIN}/reviews`} icon="review" title={t("home.clinical.reviews")} count={reviews.data?.length} state={reviews.state} empty={reviews.data?.length === 0 ? t("reviews.queue.empty") : undefined} testId="w-reviews">
            <Rows>
              {reviews.data?.slice(0, 3).map((r) => (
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
