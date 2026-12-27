import { useCallback, useEffect, useRef, useState } from 'react';
import type { DependencyList } from 'react';

import { toApiError } from '../api/client';
import type { ApiError } from '../api/client';

export interface ResourceState<T> {
  data: T | null;
  loading: boolean;
  refreshing: boolean;
  error: ApiError | null;
  reload: (options?: { silent?: boolean }) => Promise<void>;
}

/**
 * Small data-loading hook with loading / refreshing / error state and optional polling.
 * The loader is read through a ref so callers do not need to memoise it.
 */
export function useResource<T>(
  loader: () => Promise<T>,
  deps: DependencyList,
  options: { refreshMs?: number } = {},
): ResourceState<T> {
  const [data, setData] = useState<T | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const loaderRef = useRef(loader);
  loaderRef.current = loader;
  const mountedRef = useRef(true);

  const reload = useCallback(async (reloadOptions: { silent?: boolean } = {}) => {
    if (reloadOptions.silent) setRefreshing(true);
    else setLoading(true);
    try {
      const result = await loaderRef.current();
      if (mountedRef.current) {
        setData(result);
        setError(null);
      }
    } catch (caught) {
      if (mountedRef.current) setError(toApiError(caught));
    } finally {
      if (mountedRef.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    void reload();
    return () => {
      mountedRef.current = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);

  const refreshMs = options.refreshMs;
  useEffect(() => {
    if (!refreshMs) return;
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void reload({ silent: true });
    }, refreshMs);
    return () => window.clearInterval(timer);
  }, [refreshMs, reload]);

  return { data, loading, refreshing, error, reload };
}

export interface ActionState<R> {
  run: (...args: unknown[]) => Promise<R | undefined>;
  busy: boolean;
  error: ApiError | null;
  clearError: () => void;
}

export function useAction<Args extends unknown[], R>(action: (...args: Args) => Promise<R>) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);
  const actionRef = useRef(action);
  actionRef.current = action;

  const run = useCallback(async (...args: Args): Promise<R | undefined> => {
    setBusy(true);
    setError(null);
    try {
      return await actionRef.current(...args);
    } catch (caught) {
      setError(toApiError(caught));
      return undefined;
    } finally {
      setBusy(false);
    }
  }, []);

  const clearError = useCallback(() => setError(null), []);
  return { run, busy, error, clearError };
}
