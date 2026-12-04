import type { ReactNode } from "react";
import { useI18n, type MessageKey } from "../i18n/I18nProvider";

// An empty, well-structured page: heading, purpose, and a marked placeholder region.
export function Placeholder({ title, body, children }: { title: MessageKey; body: MessageKey; children?: ReactNode }) {
  const { t } = useI18n();
  return (
    <div className="stack">
      <h1>{t(title)}</h1>
      <p className="muted">{t(body)}</p>
      {children}
      <div className="page-placeholder">{t("common.comingSoon")}</div>
    </div>
  );
}
