import type { DependencyList, Dispatch, SetStateAction } from "react";
import { useEffect, useRef, useState } from "react";

import { apiErrorMessage } from "../api/client";

type UseAsyncLoadOptions<T> = {
  errorMessage: string;
  /** Maps a caught value to safe, localized UI copy. */
  formatError?: (error: unknown, fallback: string) => string;
  fallbackData?: T;
  onSuccess?: (data: T) => void;
  /**
   * Whether the loader receives an AbortSignal. Read once at the first render.
   * Toggling this value across renders is unsupported.
   */
  signalAware?: boolean;
};

type UseAsyncLoadResult<T> = {
  data: T | null;
  /** Changes on every successful first-page load, even if its cursor is unchanged. */
  revision: number;
  error: string | null;
  loading: boolean;
  /** Loads again; resolves once that load, or a later one, has settled. */
  reload: () => Promise<void>;
  setData: Dispatch<SetStateAction<T | null>>;
  setError: Dispatch<SetStateAction<string | null>>;
};

export function useAsyncLoad<T>(
  load: (signal?: AbortSignal) => Promise<T>,
  deps: DependencyList,
  options: UseAsyncLoadOptions<T>,
): UseAsyncLoadResult<T> {
  const [data, setData] = useState<T | null>(null);
  const [revision, setRevision] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [reloadKey, setReloadKey] = useState(0);
  const signalAwareRef = useRef(options.signalAware);
  // Monotonically-increasing generation token. Each effect run captures its
  // own value and any settled promise (.then / .catch / .finally) compares
  // against the latest token before touching React state, ensuring that
  // stale responses from superseded loads cannot corrupt the rendered UI.
  const generationRef = useRef(0);
  // Reloads asked, each waiting for its own load (or a later one) to settle.
  const reloadsAskedRef = useRef(0);
  const reloadWaitersRef = useRef<Array<{ key: number; settle: () => void }>>([]);
  const settleReloads = (upTo: number) => {
    const waiting = reloadWaitersRef.current;
    reloadWaitersRef.current = waiting.filter((waiter) => waiter.key > upTo);
    for (const waiter of waiting) if (waiter.key <= upTo) waiter.settle();
  };
  // A screen that goes away answers whoever waits on it.
  useEffect(() => () => settleReloads(Number.POSITIVE_INFINITY), []);
  // The query the data on screen was loaded for. A failed load keeps that
  // data only when it belongs to the same query: a reload must not wipe it,
  // but rows of another query must not stay under this one.
  const shownDepsRef = useRef<DependencyList | null>(null);

  useEffect(() => {
    generationRef.current += 1;
    const generation = generationRef.current;
    const controller = signalAwareRef.current ? new AbortController() : undefined;
    let cancelled = false;
    setLoading(true);
    setError(null);

    const isStale = () =>
      cancelled ||
      controller?.signal.aborted === true ||
      generation !== generationRef.current;

    load(controller?.signal)
      .then((nextData) => {
        if (isStale()) {
          return;
        }
        shownDepsRef.current = deps;
        setData(nextData);
        setRevision((current) => current + 1);
        options.onSuccess?.(nextData);
      })
      .catch((exc) => {
        if (isStale()) {
          return;
        }
        // Loaders can throw AbortError defensively when their request id is
        // superseded - treat it the same as a real abort instead of bubbling
        // it to the UI as an error message.
        if (exc instanceof DOMException && exc.name === "AbortError") {
          return;
        }
        setError(
          options.formatError?.(exc, options.errorMessage) ??
            apiErrorMessage(exc, options.errorMessage),
        );
        if ("fallbackData" in options) {
          // fallbackData is the "nothing loaded yet" shape. A failed RELOAD of
          // the same query keeps what is on screen (the error banner reports
          // it) instead of wiping a loaded list to an empty state that reads as
          // "there is nothing here". A failed load of another query must still
          // fall back: its rows — and its keyset cursor — belong to a query the
          // user has navigated away from, and Load more would pair that cursor
          // with the new filters.
          const shownDeps = shownDepsRef.current;
          const sameQuery =
            shownDeps !== null &&
            shownDeps.length === deps.length &&
            shownDeps.every((value, index) => Object.is(value, deps[index]));
          if (!sameQuery) shownDepsRef.current = deps;
          setData((current) =>
            current === null || !sameQuery ? options.fallbackData ?? null : current,
          );
        }
      })
      .finally(() => {
        if (isStale()) {
          return;
        }
        setLoading(false);
        settleReloads(reloadKey);
      });

    return () => {
      cancelled = true;
      controller?.abort();
    };
    // This hook intentionally accepts a caller-owned dependency tuple. `load`
    // and `options` are snapshots for that tuple; adding their inline identity
    // would turn every render into a reload.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, reloadKey]);

  return {
    data,
    revision,
    error,
    loading,
    reload: () =>
      new Promise<void>((settle) => {
        const key = ++reloadsAskedRef.current;
        reloadWaitersRef.current.push({ key, settle });
        setReloadKey(key);
      }),
    setData,
    setError,
  };
}
