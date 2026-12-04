import { useId, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from "react";

// Every input has a visible label; errors are text next to the field (never colour only).
interface FieldShellProps {
  label: string;
  hint?: string;
  error?: string;
  children: (ids: { id: string; describedBy?: string; invalid: boolean }) => ReactNode;
}

function FieldShell({ label, hint, error, children }: FieldShellProps) {
  const id = useId();
  const hintId = hint ? `${id}-hint` : undefined;
  const errId = error ? `${id}-err` : undefined;
  const describedBy = [hintId, errId].filter(Boolean).join(" ") || undefined;
  return (
    <div className="field">
      <label className="field__label" htmlFor={id}>
        {label}
      </label>
      {hint && (
        <span className="field__hint" id={hintId}>
          {hint}
        </span>
      )}
      {children({ id, describedBy, invalid: Boolean(error) })}
      {error && (
        <span className="field__error" id={errId}>
          <span aria-hidden="true">⚠</span> {error}
        </span>
      )}
    </div>
  );
}

export type InputKind = "text" | "password" | "date" | "time" | "otp" | "phone" | "search";

export interface TextInputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, "type"> {
  label: string;
  hint?: string;
  error?: string;
  kind?: InputKind;
  patient?: boolean;
}

const KIND_ATTRS: Record<InputKind, InputHTMLAttributes<HTMLInputElement>> = {
  text: { type: "text" },
  password: { type: "password" },
  date: { type: "date" },
  time: { type: "time" },
  otp: { type: "text", inputMode: "numeric", autoComplete: "one-time-code", maxLength: 6, pattern: "[0-9]{6}" },
  phone: { type: "tel", inputMode: "tel", autoComplete: "tel" },
  search: { type: "search" },
};

export function TextInput({ label, hint, error, kind = "text", patient, className, ...rest }: TextInputProps) {
  const cls = ["input", patient ? "input--patient" : "", kind === "otp" ? "input--otp" : "", className ?? ""].filter(Boolean).join(" ");
  return (
    <FieldShell label={label} hint={hint} error={error}>
      {({ id, describedBy, invalid }) => (
        <input id={id} className={cls} aria-describedby={describedBy} aria-invalid={invalid || undefined} {...KIND_ATTRS[kind]} {...rest} />
      )}
    </FieldShell>
  );
}

export interface TextAreaProps extends TextareaHTMLAttributes<HTMLTextAreaElement> {
  label: string;
  hint?: string;
  error?: string;
}

export function TextArea({ label, hint, error, className, ...rest }: TextAreaProps) {
  return (
    <FieldShell label={label} hint={hint} error={error}>
      {({ id, describedBy, invalid }) => (
        <textarea id={id} dir="auto" className={`input ${className ?? ""}`} aria-describedby={describedBy} aria-invalid={invalid || undefined} {...rest} />
      )}
    </FieldShell>
  );
}

export interface SelectProps extends SelectHTMLAttributes<HTMLSelectElement> {
  label: string;
  hint?: string;
  error?: string;
  options: { value: string; label: string }[];
}

export function Select({ label, hint, error, options, className, ...rest }: SelectProps) {
  return (
    <FieldShell label={label} hint={hint} error={error}>
      {({ id, describedBy, invalid }) => (
        <select id={id} className={`input ${className ?? ""}`} aria-describedby={describedBy} aria-invalid={invalid || undefined} {...rest}>
          {options.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      )}
    </FieldShell>
  );
}
