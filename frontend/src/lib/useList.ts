import { useCallback } from "react";
import { useSearchParams } from "react-router";
import type { Page } from "./types";
import { useApi } from "./useApi";

/** A paged list whose search, filters and page live in the address, so Back and reload keep them. */
export function useList<T>(path: string, names: string[], fixed: Record<string, string | number> = {}, defaults: Record<string, string> = {}) {
  const [params, setParams] = useSearchParams();
  const get = (name: string) => params.get(name) ?? defaults[name] ?? "";
  const set = useCallback(
    (name: string, value: string) =>
      setParams(
        (old) => {
          const next = new URLSearchParams(old);
          next.set(name, value);
          if (name !== "page") next.delete("page");
          return next;
        },
        { replace: true },
      ),
    [setParams],
  );
  const query = new URLSearchParams();
  for (const [k, v] of Object.entries(fixed)) query.set(k, String(v));
  for (const name of [...names, "page"]) if (get(name)) query.set(name, get(name));
  return { ...useApi<Page<T>>(`${path}?${query}`), get, set };
}
