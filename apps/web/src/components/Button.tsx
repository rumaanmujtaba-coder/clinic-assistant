import type { ButtonHTMLAttributes, ReactNode } from "react";

// Variants per ui-guidelines §8. The emergency action variant is NOT here: it exists only
// inside RedFlagBanner (H17-C1). Destructive actions use "secondary" with explicit text.
export type ButtonVariant = "primary" | "secondary" | "ghost";

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  loading?: boolean;
  patient?: boolean; // 44 × 44 px minimum touch target
  icon?: ReactNode;
}

export function Button({ variant = "primary", loading = false, patient = false, icon, children, className, disabled, type, ...rest }: ButtonProps) {
  const cls = ["btn", `btn--${variant}`, patient ? "btn--patient" : "", className ?? ""].filter(Boolean).join(" ");
  return (
    <button
      type={type ?? "button"}
      className={cls}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      {...rest}
    >
      {loading ? <span className="btn__spinner" aria-hidden="true" /> : icon ? <span aria-hidden="true">{icon}</span> : null}
      {children}
    </button>
  );
}
