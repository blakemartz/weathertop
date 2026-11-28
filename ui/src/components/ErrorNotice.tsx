import { TriangleAlertIcon } from "lucide-react";

import { ApiError } from "@/api/client";

/** A failed call, said plainly. A 503 not_ready is the API still loading its sources, so say that. */
export function ErrorNotice({ error, title = "Something went wrong" }: { error: unknown; title?: string }) {
  const message = error instanceof Error ? error.message : String(error);
  const notReady = error instanceof ApiError && error.code === "not_ready";
  return (
    <div role="alert" className="flex gap-3 rounded-lg border border-destructive/40 bg-destructive/5 p-4 text-sm">
      <TriangleAlertIcon className="mt-0.5 size-4 shrink-0 text-destructive" aria-hidden="true" />
      <div className="grid grid-cols-1 gap-1">
        <p className="font-medium">{notReady ? "The rates are still loading" : title}</p>
        <p>{notReady ? "Weathertop has just started and is reading its sources. Try again in a minute." : message}</p>
        {error instanceof ApiError && error.code !== "not_ready" && (
          <p className="text-xs text-muted-foreground">Code: {error.code}</p>
        )}
      </div>
    </div>
  );
}
