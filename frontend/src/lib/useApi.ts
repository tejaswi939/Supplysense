import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "./api";

/** GET with loading and error state. Pass null to skip. A slower, older answer never replaces a newer one. */
export function useApi<T>(path: string | null) {
  const [state, setState] = useState<{ path: string | null; data?: T; error?: ApiError }>({ path: null });
  const [version, setVersion] = useState(0);
  useEffect(() => {
    if (path === null) return;
    const stop = new AbortController();
    api<T>("GET", path, undefined, stop.signal).then(
      (data) => !stop.signal.aborted && setState({ path, data }),
      (e) => {
        if (stop.signal.aborted) return;
        setState({ path, error: e instanceof ApiError ? e : new ApiError(0, "unknown", "Something went wrong.") });
      },
    );
    return () => stop.abort();
  }, [path, version]);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  const current = state.path === path;
  return { data: state.data, error: current ? state.error : undefined, loading: path !== null && !current, reload };
}
