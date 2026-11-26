import { QueryClient } from "@tanstack/react-query";

import { ApiError } from "@/api/client";

/** The data changes at most hourly: a minute's staleness costs nothing, and pages revisit without a call. */
export function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 60_000,
        refetchOnWindowFocus: false,
        // A 4xx won't change on a retry; a network blip, a 5xx or a 503 not_ready (the API starting) might.
        retry: (count, error) => count < 2 && !(error instanceof ApiError && error.status >= 400 && error.status < 500),
      },
    },
  });
}
