import { useState, type ReactNode } from "react";
import { Link } from "react-router";
import { useI18n, type MessageKey } from "../i18n/I18nProvider";
import { reasonText } from "../reasons";
import { RedFlagTile } from "./alerts/RedFlagBanner";
import { Reasons } from "./Reasons";
import { RecordList } from "./RecordList";
import { SlideOver } from "./SlideOver";
import { SeverityPill } from "./StatusBadge";
import type { LoadState } from "./useLoad";
import { useAge } from "./Waiting";
import { When } from "./When";
import { Widget } from "./Widget";

export interface HomeFlag {
  key: string;
  severity: string;
  codes: string[];
  patient: string | null;
  at: string;
  /** What has happened to it, in words. */
  state: string;
  action?: ReactNode;
}

const SHOWN = 10;

// The first tile on a staff home page: how many red flags are open, how many nobody has acted on yet
// (front desk), the newest one, and a button to the page with all of them. Pressing the tile lists
// them beside the page. With none open, or when the list cannot be read, it is an ordinary card that
// says so (never a reassuring 0). The full banners, with all three actions, are on the Live queue (H17-C2).
export function RedFlagWidget({ flags, summary, waiting, state, to, goTo, testId }: {
  flags: HomeFlag[];
  /** "20 open · 0 not yet actioned" */
  summary: string;
  /** How many have no recorded action yet (front desk); the tile is an alert while there are any. */
  waiting?: number;
  state: LoadState;
  to: string;
  goTo: MessageKey;
  testId: string;
}) {
  const { t } = useI18n();
  const age = useAge();
  const [open, setOpen] = useState(false);
  if (state !== "ready" || flags.length === 0) {
    return <Widget to={to} icon="flag" title={t("home.desk.redFlags")} state={state} empty={t("home.desk.redFlags.none")} testId={testId} />;
  }
  const newest = flags[0];
  const why = (f: HomeFlag) => (f.codes.length ? [...new Set(f.codes.map((c) => reasonText(c, t)))].join(", ") : t("fd.redflag.noReason"));
  const ago = age(newest.at);
  return (
    <>
      <RedFlagTile waiting={waiting ?? flags.length} testId={testId}>
        <div className="widget__head">
          <span className="widget__icon" aria-hidden="true">⚠</span>
          <h2>
            <button type="button" className="widget__open" aria-expanded={open} onClick={() => setOpen((o) => !o)}>{t("home.desk.redFlags")}</button>
          </h2>
          <strong className="widget__count">{flags.length}</strong>
        </div>
        <p className="red-tile__state">{summary}</p>
        <p className="red-tile__newest">
          {t("home.flags.newest")}: <strong dir="auto">{why(newest)}</strong>{" "}
          {/* The age changes every minute; hidden from the alert so it is not read out again each time. */}
          {ago && <span className="nowrap" aria-hidden="true">· {t("age.ago", { time: ago })}</span>}
        </p>
        <Link className="btn btn--sm red-tile__go" to={to}>{t(goTo)}</Link>
      </RedFlagTile>
      {open && (
        <SlideOver title={t("home.desk.redFlags")} onClose={() => setOpen(false)} testId={`${testId}-list`}>
          <RecordList
            caption={t("home.desk.redFlags")}
            rows={flags.slice(0, SHOWN)}
            rowKey={(f) => f.key}
            tone={() => "flag"}
            columns={[
              { key: "why", line: 1, header: t("fd.col.reason"), render: (f) => (f.codes.length ? <Reasons codes={f.codes} /> : t("fd.redflag.noReason")) },
              { key: "level", line: 1, header: t("fd.col.urgency"), render: (f) => <SeverityPill level={f.severity} escalation /> },
              { key: "who", line: 2, header: t("fd.col.patient"), render: (f) => <span dir="auto">{f.patient ?? t("fd.redflag.unverified")}</span> },
              { key: "time", line: 2, header: t("fd.col.time"), render: (f) => <When at={f.at} /> },
              { key: "state", line: 2, header: t("fd.col.status"), render: (f) => <strong>{f.state}</strong> },
              { key: "do", line: "end", header: t("fd.col.actions"), render: (f) => f.action },
            ]}
          />
          {flags.length > SHOWN && <p className="muted">{t("list.countOf", { n: SHOWN, total: flags.length })}</p>}
          <Link className="btn btn--secondary" to={to}>{t(goTo)}</Link>
        </SlideOver>
      )}
    </>
  );
}
