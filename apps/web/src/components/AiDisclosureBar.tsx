import { useI18n } from "../i18n/I18nProvider";

// Persistent on every patient page (ui-guidelines §6, design-doc §7). Rendered by the patient
// layout itself, so no patient route can omit it (tests/routing.test.tsx).
export function AiDisclosureBar({ onHuman }: { onHuman?: () => void }) {
  const { t } = useI18n();
  return (
    <aside className="ai-disclosure" aria-label={t("disclosure.text")} data-testid="ai-disclosure">
      <p className="ai-disclosure__text">
        <span aria-hidden="true">ℹ </span>
        {t("disclosure.text")} <span className="muted">{t("disclosure.noAdvice")}</span>
      </p>
      <button type="button" className="btn btn--secondary btn--patient" onClick={onHuman}>
        {t("disclosure.human")}
      </button>
    </aside>
  );
}
