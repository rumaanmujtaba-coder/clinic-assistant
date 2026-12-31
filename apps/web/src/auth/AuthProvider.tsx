import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import * as api from "./api";
import type { User } from "./api";

// The opaque session token is kept in sessionStorage (cleared when the tab closes), never in
// localStorage and never in a URL. The server stores only its SHA-256 (ADR 0010).
const TOKEN_KEY = "clinic.session.v1";
/** The admin home's figures (pages/admin/homeFigures.ts) belong to one sign-in. */
export const HOME_FIGURES_KEY = "clinic.adminhome.v1";

function readToken(): string | null {
  try {
    return window.sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}
function writeToken(token: string | null): void {
  try {
    window.sessionStorage.removeItem(HOME_FIGURES_KEY);
    if (token) window.sessionStorage.setItem(TOKEN_KEY, token);
    else window.sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    /* session lasts for this page only */
  }
}

export type AuthStatus = "loading" | "signedOut" | "signedIn";

interface AuthValue {
  status: AuthStatus;
  user: User | null;
  /** Staff bearer token for API calls (same value as in sessionStorage); null when signed out. */
  token: string | null;
  signIn: (username: string, password: string) => Promise<User>;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState<string | null>(() => readToken());
  const [user, setUser] = useState<User | null>(null);
  const [status, setStatus] = useState<AuthStatus>(() => (readToken() ? "loading" : "signedOut"));

  useEffect(() => {
    if (!token || user) return;
    let cancelled = false;
    api
      .me(token)
      .then((u) => {
        if (!cancelled) {
          setUser(u);
          setStatus("signedIn");
        }
      })
      .catch(() => {
        if (!cancelled) {
          writeToken(null);
          setToken(null);
          setStatus("signedOut");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [token, user]);

  const signIn = useCallback(async (username: string, password: string) => {
    const t = await api.login(username, password);
    const u = await api.me(t);
    writeToken(t);
    setToken(t);
    setUser(u);
    setStatus("signedIn");
    return u;
  }, []);

  const signOut = useCallback(async () => {
    const t = token;
    writeToken(null);
    setToken(null);
    setUser(null);
    setStatus("signedOut");
    if (t) await api.logout(t);
  }, [token]);

  const value = useMemo(() => ({ status, user, token, signIn, signOut }), [status, user, token, signIn, signOut]);
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthValue {
  const v = useContext(AuthContext);
  if (!v) throw new Error("useAuth outside AuthProvider");
  return v;
}
