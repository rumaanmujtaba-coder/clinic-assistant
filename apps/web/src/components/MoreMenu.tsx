import { useI18n } from "../i18n/I18nProvider";
import { Icon } from "./Icon";
import { Popover } from "./Popover";

export interface MoreItem {
  key: string;
  label: string;
  onSelect: () => void;
  disabled?: boolean;
  testId?: string;
}

/** "⋯": the less common actions of one row. `name` says whose row it is. */
export function MoreMenu({ name, items, testId }: { name: string; items: MoreItem[]; testId?: string }) {
  const { t } = useI18n();
  if (items.length === 0) return null;
  return (
    <Popover button={<Icon name="more" />} buttonClass="icon-btn" label={t("list.more", { name })} panelClass="menu__panel--list" testId={testId}>
      {(close) => (
        <ul>
          {items.map((i) => (
            <li key={i.key}>
              <button
                type="button"
                className="menu__item"
                disabled={i.disabled}
                data-testid={i.testId}
                onClick={() => {
                  close();
                  i.onSelect();
                }}
              >
                {i.label}
              </button>
            </li>
          ))}
        </ul>
      )}
    </Popover>
  );
}
