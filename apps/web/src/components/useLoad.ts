import { useCallback, useEffect, useState } from "react";

export type LoadState = "loading" | "error" | "ready";

/** One list for a home card, read again every `everyMs`. A failed refresh shows the error state, not
 * old numbers. `fetcher: null` = this role or visitor has no such card (nothing is requested). */
export function useLoad<T>(fetcher: (() => Promise<T>) | null, everyMs?: number) {
  const [data, setData] = useState<T | null>(null);
  const [state, setState] = useState<LoadState>("loading");
  const [turn, setTurn] = useState(0);
  useEffect(() => {
    if (!fetcher) return;
    let live = true;
    const load = () =>
      fetcher().then(
        (d) => {
          if (!live) return;
          setData(d);
          setState("ready");
        },
        () => {
          if (!live) return;
          setData(null);
          setState("error");
        },
      );
    void load();
    const h = everyMs ? window.setInterval(() => void load(), everyMs) : undefined;
    return () => {
      live = false;
      window.clearInterval(h);
    };
  }, [fetcher, everyMs, turn]);
  const reload = useCallback(() => setTurn((n) => n + 1), []);
  return { data, state, reload };
}
