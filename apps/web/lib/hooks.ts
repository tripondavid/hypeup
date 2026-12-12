"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { errorText } from "./errors";

/** Loads a value and, with everyMs, keeps it fresh. The last good value stays on screen if a refresh fails. */
export function useLoad<T>(load: () => Promise<T>, key: string, everyMs = 0) {
  const [state, setState] = useState<{ key: string; data?: T; error?: string }>({ key });
  const latest = useRef(load);
  latest.current = load;
  const activeKey = useRef(key);
  activeKey.current = key;
  const current = useRef(0);

  const reload = useCallback(async () => {
    if (activeKey.current !== key) return;
    const run = ++current.current;
    try {
      const data = await latest.current();
      if (run === current.current) setState({ key, data });
    } catch (error) {
      if (run === current.current) setState(old => ({ key, data: old.key === key ? old.data : undefined, error: errorText(error) }));
    }
  }, [key]);

  const update = useCallback((apply: (data: T | undefined) => T) => {
    if (activeKey.current !== key) return;
    // An in-flight refresh may predate the change that the caller just saved.
    current.current++;
    setState(old => ({ key, data: apply(old.key === key ? old.data : undefined) }));
  }, [key]);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    async function tick() {
      await reload();
      if (everyMs && !stopped) timer = setTimeout(tick, everyMs);
    }
    tick();
    return () => { stopped = true; clearTimeout(timer); current.current++; };
  }, [reload, everyMs]);

  const fresh = state.key === key;
  return { data: fresh ? state.data : undefined, error: fresh ? state.error : undefined, reload, update };
}

/** Runs one action at a time and keeps its error message. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>();
  const run = useCallback(async (action: () => Promise<unknown>) => {
    setBusy(true);
    setError(undefined);
    try { await action(); } catch (problem) { setError(problem); } finally { setBusy(false); }
  }, []);
  return { busy, error, message: error ? errorText(error) : "", run, clear: useCallback(() => setError(undefined), []) };
}
