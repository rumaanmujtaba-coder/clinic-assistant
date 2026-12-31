import { useCallback, useEffect, useState, type FormEvent } from "react";
import { getOutbox, simulateInbound } from "../../api/frontdesk";
import type { InboundOutcome, OutboxItem } from "../../api/types";
import { fmtDateTime, textLang } from "../../format";
import { useI18n, type MessageKey } from "../../i18n/I18nProvider";
import { AlertBanner } from "../../components/AlertBanner";
import { Button } from "../../components/Button";
import { Icon } from "../../components/Icon";
import { Loading } from "../../components/Loading";
import { TextArea, TextInput } from "../../components/Field";
import { Table } from "../../components/Table";
import { ErrorText, staffErrorKey, useStaffToken } from "./shared";

const OUTCOME_KEY: Record<InboundOutcome, MessageKey> = {
  accepted: "fd.inbound.outcome.accepted",
  to_front_desk: "fd.inbound.outcome.to_front_desk",
  no_live_offer: "fd.inbound.outcome.no_live_offer",
};

// Mock SMS outbox (ADR 0008): what the SMS adapter would have sent. Nothing leaves the machine.
// rendered_text is the gated render of an approved template, shown with dir="auto".
export function OutboxPage() {
  const { t, lang } = useI18n();
  const token = useStaffToken();
  const [items, setItems] = useState<OutboxItem[] | null>(null);
  const [error, setError] = useState<MessageKey | null>(null);
  const [busy, setBusy] = useState(false);
  const [from, setFrom] = useState("");
  const [body, setBody] = useState("");
  const [formErr, setFormErr] = useState<{ from?: string; body?: string }>({});
  const [outcome, setOutcome] = useState<InboundOutcome | null>(null);
  const [sending, setSending] = useState(false);

  const load = useCallback(async () => {
    setBusy(true);
    try {
      setItems(await getOutbox(token));
      setError(null);
    } catch (err) {
      setItems([]);
      setError(staffErrorKey(err));
    } finally {
      setBusy(false);
    }
  }, [token]);

  useEffect(() => {
    void load();
  }, [load]);

  async function simulate(e: FormEvent) {
    e.preventDefault();
    const errs: typeof formErr = {};
    if (!from.trim()) errs.from = t("fd.inbound.error.from");
    if (!body.trim()) errs.body = t("fd.inbound.error.body");
    setFormErr(errs);
    if (errs.from || errs.body) return;
    setSending(true);
    setOutcome(null);
    setError(null);
    try {
      const r = await simulateInbound(token, from.trim(), body.trim());
      setOutcome(r.outcome);
      await load();
    } catch (err) {
      setError(staffErrorKey(err));
    } finally {
      setSending(false);
    }
  }

  return (
    <div className="stack fd-page">
      <div className="row page-head">
        <h1>{t("page.frontdesk.outbox.title")}</h1>
        <Button variant="secondary" icon={<Icon name="refresh" />} loading={busy} onClick={() => void load()}>
          {t("fd.refresh")}
        </Button>
      </div>
      <p className="muted">{t("page.frontdesk.outbox.body")}</p>
      <ErrorText k={error} />
      {items === null ? (
        <Loading />
      ) : items.length === 0 ? (
        <p className="empty-state">{t("fd.outbox.empty")}</p>
      ) : (
        <Table
          caption={t("page.frontdesk.outbox.title")}
          rows={items}
          rowKey={(i) => i.id}
          columns={[
            { key: "to", header: t("fd.col.to"), render: (i) => <bdi dir="ltr">{i.to_number}</bdi> },
            { key: "tpl", header: t("fd.col.template"), render: (i) => <code dir="ltr">{i.template_key}</code> },
            { key: "text", header: t("fd.col.text"), render: (i) => <p className="outbox-text" dir="auto" lang={textLang(i.rendered_text)} data-testid="outbox-text">{i.rendered_text}</p> },
            { key: "time", header: t("fd.col.time"), render: (i) => <bdi>{fmtDateTime(i.created_at, lang)}</bdi> },
          ]}
        />
      )}

      <section className="card stack" aria-labelledby="fd-inbound-h">
        <h2 id="fd-inbound-h">{t("fd.inbound.title")}</h2>
        <p className="muted">{t("fd.inbound.intro")}</p>
        {outcome && (
          <div data-testid="inbound-outcome">
            <AlertBanner kind="info" title={t("fd.inbound.outcome")}>
              {t(OUTCOME_KEY[outcome] ?? "fd.inbound.outcome.to_front_desk")}
            </AlertBanner>
          </div>
        )}
        <form className="stack" onSubmit={simulate} noValidate>
          <TextInput label={t("fd.inbound.from")} kind="phone" value={from} onChange={(e) => setFrom(e.target.value)} error={formErr.from} dir="ltr" />
          <TextArea label={t("fd.inbound.body")} value={body} onChange={(e) => setBody(e.target.value)} error={formErr.body} rows={2} maxLength={1000} />
          <div className="row">
            <Button type="submit" loading={sending}>
              {t("fd.inbound.submit")}
            </Button>
          </div>
        </form>
      </section>
    </div>
  );
}
