import { getAiQuality, getHealth, getOperations } from "../../api/admin";
import { HOME_FIGURES_KEY } from "../../auth/AuthProvider";

// Each of the three admin views writes one audit row when it is read, so the home page reads each at
// most once per sign-in (owner decision 2026-12-31). The answers (counts and service names only) are
// kept in sessionStorage, so a reload does not read again; signing in or out clears them
// (AuthProvider). A failed read is not kept.
const READ = { operations: getOperations, health: getHealth, quality: getAiQuality };
type Part = keyof typeof READ;
type Answer<P extends Part> = Awaited<ReturnType<(typeof READ)[P]>>;

let pending: { token: string | null; parts: Partial<Record<Part, Promise<unknown>>> } = { token: null, parts: {} };

function stored(): Partial<Record<Part, unknown>> {
  try {
    return JSON.parse(window.sessionStorage.getItem(HOME_FIGURES_KEY) ?? "{}") as Partial<Record<Part, unknown>>;
  } catch {
    return {};
  }
}

export function readOnce<P extends Part>(part: P, token: string | null): Promise<Answer<P>> {
  const kept = stored()[part];
  if (kept) return Promise.resolve(kept as Answer<P>);
  if (pending.token !== token) pending = { token, parts: {} };
  const { parts } = pending;
  parts[part] ??= READ[part](token).then(
    (d) => {
      try {
        window.sessionStorage.setItem(HOME_FIGURES_KEY, JSON.stringify({ ...stored(), [part]: d }));
      } catch {
        /* storage blocked: `parts` still keeps it until the page is reloaded */
      }
      return d;
    },
    (err: unknown) => {
      delete parts[part];
      throw err;
    },
  );
  return parts[part] as Promise<Answer<P>>;
}
