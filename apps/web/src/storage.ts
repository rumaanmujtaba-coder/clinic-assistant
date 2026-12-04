// localStorage access is always try/catch-guarded (ui-guidelines §2): private mode, a full quota
// or a disabled store must never break the page. Only preferences are stored here, never PHI
// and never the session token.
export function readPref(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

export function writePref(key: string, value: string): void {
  try {
    window.localStorage.setItem(key, value);
  } catch {
    /* preference not remembered; the UI still works */
  }
}
