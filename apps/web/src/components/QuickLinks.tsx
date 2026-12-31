import { Link } from "react-router";
import { useI18n } from "../i18n/I18nProvider";
import { Icon, type IconName } from "./Icon";

/** Things to start from a home page: each opens the page (or its form) that already does it. */
export function QuickLinks({ items }: { items: { to: string; icon: IconName; label: string }[] }) {
  const { t } = useI18n();
  return (
    <ul className="quick-links" aria-label={t("quick.label")}>
      {items.map((i) => (
        <li key={i.to}>
          <Link className="quick-link" to={i.to}><Icon name={i.icon} />{i.label}</Link>
        </li>
      ))}
    </ul>
  );
}
