import type { ReactNode } from "react";
import { Link } from "react-router";
import { fmtDateTime } from "../format";
import { useI18n, type MessageKey } from "../i18n/I18nProvider";
import { RedFlagPanel } from "./alerts/RedFlagBanner";
import { Reasons } from "./Reasons";
import type { LoadState } from "./useLoad";
import { Widget } from "./Widget";

export interface HomeFlag {
  key: string;
  severity: string;
  codes: string[];
  patient: string | null;
  at: string;
  /** Extra words after the time (e.g. "Action recorded"). */
  note?: string;
  action?: ReactNode;
}

// The first thing on a staff home page: how many red flags are open, and three of them with the
// reason in plain words. With none open, or when the list cannot be read, it is an ordinary card
// that says so (never a reassuring 0). `waiting`: how many still need an action.
export function RedFlagWidget({ flags, waiting, state, to, seeAll, testId }: {
  flags: HomeFlag[];
  waiting?: number;
  state: LoadState;
  to: string;
  seeAll: MessageKey;
  testId: string;
}) {
  const { t, tOr, lang } = useI18n();
  if (state !== "ready" || flags.length === 0) {
    return <Widget to={to} icon="flag" title={t("home.desk.redFlags")} state={state} empty={t("home.desk.redFlags.none")} testId={testId} />;
  }
  return (
    <RedFlagPanel
      waiting={waiting ?? flags.length}
      testId={testId}
      head={
        <>
          <h2>{t("home.desk.redFlags")}</h2>
          <strong className="widget__count">{flags.length}</strong>
          {waiting !== undefined && <span>{t("home.flags.waiting", { n: waiting })}</span>}
          <Link to={to}>{t(seeAll)}</Link>
        </>
      }
    >
      <ul>
        {flags.slice(0, 3).map((f) => (
          <li key={f.key}>
            <div className="redflag-panel__what">
              <strong>{f.codes.length ? <Reasons codes={f.codes} /> : t("fd.redflag.noReason")}</strong>
              <span>
                {tOr(`urgency.${f.severity}`, f.severity)} · <bdi>{f.patient ?? t("fd.redflag.unverified")}</bdi> · <bdi>{fmtDateTime(f.at, lang)}</bdi>
                {f.note && ` · ${f.note}`}
              </span>
            </div>
            {f.action}
          </li>
        ))}
      </ul>
    </RedFlagPanel>
  );
}
