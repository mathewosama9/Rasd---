"use client";

import { useCallback, useEffect, useState } from "react";

function read<T extends string>(name: string, allowed: readonly T[], fallback: T): T {
  if (typeof window === "undefined") return fallback;
  const v = new URLSearchParams(window.location.search).get(name);
  return v !== null && (allowed as readonly string[]).includes(v) ? (v as T) : fallback;
}

/**
 * A tab (or any one-of-N choice) that lives in the URL query, e.g. `/app/settings?tab=telegram`:
 * refresh keeps it, the link can be shared, and Back/Forward step between choices.
 * Pages using it render only in the browser (after /auth/me), so reading the URL on first render is safe.
 *
 * `reset` lists other query keys to drop when the choice changes (e.g. a sub-filter of the old tab).
 */
export function useUrlParam<T extends string>(
  name: string,
  allowed: readonly T[],
  fallback: T,
  reset: readonly string[] = [],
): [T, (v: T) => void] {
  const [value, setValue] = useState<T>(() => read(name, allowed, fallback));

  useEffect(() => {
    const onPop = () => setValue(read(name, allowed, fallback));
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, [name, allowed, fallback]);

  const set = useCallback(
    (v: T) => {
      setValue(v);
      const url = new URL(window.location.href);
      if (url.searchParams.get(name) === v) return;
      if (v === fallback) url.searchParams.delete(name);
      else url.searchParams.set(name, v);
      for (const k of reset) url.searchParams.delete(k);
      window.history.pushState(null, "", url.pathname + url.search + url.hash);
    },
    [name, fallback, reset],
  );

  return [value, set];
}
