import { useEffect, useState } from "react";
import { getProviders, getSlots, getSpecialties } from "../api/patient";
import type { Provider, Slot } from "../api/types";
import { fmtDateTime, todayLocal } from "../format";
import { useI18n } from "../i18n/I18nProvider";
import { SpecialtyIcon } from "../components/Icon";
import { Button } from "../components/Button";
import { Loading } from "../components/Loading";
import { Select, TextInput } from "../components/Field";

export function useSpecialtyLabel() {
  const { tOr } = useI18n();
  return (code: string | null | undefined) => (code ? tOr(`specialty.${code}`, code) : "");
}

// Find an open slot: specialty, optional provider, date → open slots (no verification needed
// to SEE times; booking needs a verified session). Used for booking and for rescheduling.
export function SlotFinder({ onChoose, chooseLabel, initialSpecialty = "", initialProvider = "", initialDate, refreshKey = 0, excludeSlotId }: {
  onChoose: (slot: Slot) => void;
  chooseLabel: (slot: Slot) => string;
  initialSpecialty?: string;
  initialProvider?: string;
  initialDate?: string;
  refreshKey?: number;
  excludeSlotId?: string;
}) {
  const { t, lang } = useI18n();
  const specialtyLabel = useSpecialtyLabel();
  const [specialties, setSpecialties] = useState<string[]>([]);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [specialty, setSpecialty] = useState(initialSpecialty);
  const [providerId, setProviderId] = useState(initialProvider);
  const [date, setDate] = useState(initialDate ?? todayLocal());
  const [slots, setSlots] = useState<Slot[] | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    getSpecialties().then(setSpecialties, () => setSpecialties([]));
  }, []);

  useEffect(() => {
    let cancelled = false;
    getProviders(specialty || undefined).then(
      (p) => !cancelled && setProviders(p),
      () => !cancelled && setProviders([]),
    );
    return () => {
      cancelled = true;
    };
  }, [specialty]);

  useEffect(() => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) {
      setSlots(null);
      return;
    }
    let cancelled = false;
    setSlots(null);
    setError(false);
    getSlots({ date, specialty: specialty || undefined, provider_id: providerId || undefined }).then(
      (s) => !cancelled && setSlots(s),
      () => {
        if (!cancelled) {
          setError(true);
          setSlots([]);
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, [date, specialty, providerId, refreshKey]);

  const shown = (slots ?? []).filter((s) => s.id !== excludeSlotId);

  return (
    <div className="stack slot-finder">
      <div className="finder-fields">
        <Select
          label={t("book.find.specialty")}
          className="input--patient"
          value={specialty}
          onChange={(e) => {
            setSpecialty(e.target.value);
            setProviderId("");
          }}
          options={[{ value: "", label: t("book.find.anySpecialty") }, ...specialties.map((s) => ({ value: s, label: specialtyLabel(s) }))]}
        />
        <Select
          label={t("book.find.provider")}
          className="input--patient"
          value={providerId}
          onChange={(e) => setProviderId(e.target.value)}
          options={[{ value: "", label: t("book.find.anyProvider") }, ...providers.map((p) => ({ value: p.id, label: p.display_name }))]}
        />
        <TextInput label={t("book.find.date")} kind="date" value={date} min={todayLocal()} onChange={(e) => setDate(e.target.value)} patient />
      </div>

      <div aria-live="polite" className="stack">
        {slots === null ? (
          <Loading />
        ) : error ? (
          <p className="field__error">
            <span aria-hidden="true">⚠</span> {t("book.find.error")}
          </p>
        ) : shown.length === 0 ? (
          <p className="empty-state">{t("book.find.none")}</p>
        ) : (
          <>
            <p className="muted">{t("book.find.count", { n: shown.length })}</p>
            <ul className="slot-list slot-grid" aria-label={t("book.find.results")}>
              {shown.map((s) => (
                <li key={s.id} className="slot-item" data-testid="slot">
                  <div className="slot-item__info">
                    <span className="slot-item__time">
                      <bdi>{fmtDateTime(s.starts_at, lang)}</bdi>
                    </span>
                    <span dir="auto">{s.provider_name}</span>
                    <span className="muted with-icon"><SpecialtyIcon code={s.specialty} size={18} />{specialtyLabel(s.specialty)}</span>
                  </div>
                  <Button patient aria-label={chooseLabel(s)} onClick={() => onChoose(s)}>
                    {t("book.find.choose")}
                  </Button>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </div>
  );
}
