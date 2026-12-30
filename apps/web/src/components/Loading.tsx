import { useI18n } from "../i18n/I18nProvider";

// Loading state: the word stays (screen readers, and nobody has to guess), with still grey bars in
// the shape of what is coming. The bars do not move (ui-guidelines §1).
export function Loading({ rows = 3 }: { rows?: number }) {
  const { t } = useI18n();
  return (
    <div className="loading">
      <p className="muted" role="status">{t("common.loading")}</p>
      <div className="skeleton" aria-hidden="true">
        {Array.from({ length: rows }, (_, i) => <span key={i} />)}
      </div>
    </div>
  );
}
