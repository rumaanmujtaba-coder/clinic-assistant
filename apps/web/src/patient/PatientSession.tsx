import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { getStatus, patientLogout } from "../api/patient";
import type { PublicStatus } from "../api/types";

// Verified patient session (POST /patient/verify/confirm → session_token, 30 min, one patient).
// Kept in sessionStorage only (cleared when the tab closes): never localStorage, never a URL.
// It is sent as the X-Patient-Session header (src/api/http.ts).
export const PATIENT_TOKEN_KEY = "clinic.patient.session.v1";

function readToken(): string | null {
  try {
    return window.sessionStorage.getItem(PATIENT_TOKEN_KEY);
  } catch {
    return null;
  }
}
function writeToken(token: string | null): void {
  try {
    if (token) window.sessionStorage.setItem(PATIENT_TOKEN_KEY, token);
    else window.sessionStorage.removeItem(PATIENT_TOKEN_KEY);
  } catch {
    /* the session lasts for this page only */
  }
}

/** "unknown" until GET /public/status answers; a failed call counts as limited. */
export type AssistantState = "unknown" | "available" | "limited";

interface PatientSessionValue {
  token: string | null;
  setToken: (token: string) => void;
  /** Drop the session locally (e.g. after a 401 verification_required). */
  clear: () => void;
  logout: () => Promise<void>;
  assistant: AssistantState;
  clinicPhone: string | null;
}

const Ctx = createContext<PatientSessionValue | null>(null);

export function PatientSessionProvider({ children }: { children: ReactNode }) {
  const [token, setTokenState] = useState<string | null>(() => readToken());
  const [status, setStatus] = useState<{ assistant: AssistantState; phone: string | null }>({ assistant: "unknown", phone: null });

  useEffect(() => {
    let cancelled = false;
    getStatus()
      .then((s: PublicStatus) => {
        if (cancelled) return;
        const phone = typeof s.clinic_phone === "string" && s.clinic_phone.trim() ? s.clinic_phone : null;
        setStatus({ assistant: s.assistant === "available" ? "available" : "limited", phone });
      })
      .catch(() => {
        if (!cancelled) setStatus({ assistant: "limited", phone: null });
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const setToken = useCallback((t: string) => {
    writeToken(t);
    setTokenState(t);
  }, []);
  const clear = useCallback(() => {
    writeToken(null);
    setTokenState(null);
  }, []);
  const logout = useCallback(async () => {
    const t = token;
    clear();
    if (t) await patientLogout(t);
  }, [token, clear]);

  const value = useMemo(
    () => ({ token, setToken, clear, logout, assistant: status.assistant, clinicPhone: status.phone }),
    [token, setToken, clear, logout, status],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function usePatientSession(): PatientSessionValue {
  const v = useContext(Ctx);
  if (!v) throw new Error("usePatientSession outside PatientSessionProvider");
  return v;
}
