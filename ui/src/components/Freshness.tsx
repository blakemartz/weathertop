import type { Meta } from "@/api/client";
import { formatDateTime, fromNow } from "@/lib/format";

/** When the data on the page was loaded from its sources: the oldest of them, from the response's meta. */
export function Freshness({ meta }: { meta: Meta | undefined }) {
  const loaded = (meta?.sources ?? []).map((s) => s.loaded_at).filter((t): t is string => !!t).sort();
  if (!loaded.length) return null;
  const oldest = loaded[0];
  return (
    <p className="text-xs text-muted-foreground" title={`Sources loaded between ${formatDateTime(oldest)} and ${formatDateTime(loaded.at(-1))}`}>
      Sources read {fromNow(oldest)}
    </p>
  );
}
