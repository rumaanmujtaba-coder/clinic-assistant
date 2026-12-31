/** One view of a few (day / week, grouped / list): the chosen one is filled and bold. */
export function Segmented<T extends string>({ label, options, value, onChange }: { label: string; options: { value: T; label: string; testId?: string }[]; value: T; onChange: (v: T) => void }) {
  return (
    <div className="segmented" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={value === o.value} onClick={() => onChange(o.value)} data-testid={o.testId}>
          {o.label}
        </button>
      ))}
    </div>
  );
}
