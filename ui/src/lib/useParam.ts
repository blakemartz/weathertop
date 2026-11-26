import { useCallback } from "react";
import { useSearchParams } from "react-router";

/** One query-string parameter as state: the URL is the state, so a view can be shared or bookmarked. */
export function useParam(name: string, fallback = ""): [string, (value: string) => void] {
  const [params, setParams] = useSearchParams();
  const value = params.get(name) ?? fallback;
  const set = useCallback(
    (next: string) => {
      setParams(
        (current) => {
          const p = new URLSearchParams(current);
          if (next === "" || next === fallback) p.delete(name);
          else p.set(name, next);
          return p;
        },
        { replace: true },
      );
    },
    [name, fallback, setParams],
  );
  return [value, set];
}

/** Set several query-string parameters in one update. Two setters called in a row don't compose: each starts
 * from the same URL, so the second would undo the first. "" removes a parameter. */
export function useSetParams(): (values: Record<string, string>) => void {
  const [, setParams] = useSearchParams();
  return useCallback(
    (values: Record<string, string>) => {
      setParams(
        (current) => {
          const p = new URLSearchParams(current);
          for (const [k, v] of Object.entries(values)) {
            if (v === "") p.delete(k);
            else p.set(k, v);
          }
          return p;
        },
        { replace: true },
      );
    },
    [setParams],
  );
}
