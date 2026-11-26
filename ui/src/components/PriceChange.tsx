import { ArrowRightIcon } from "lucide-react";

import { dimensionLabel, money } from "@/lib/format";
import type { PriceDiff } from "@/lib/prices";

/** "Input $2.50 → $3.00", one line per price that changed (standard first, then each variant's). */
export function PriceChange({ diffs, limit }: { diffs: PriceDiff[]; limit?: number }) {
  if (!diffs.length) return null;
  const shown = limit ? diffs.slice(0, limit) : diffs;
  return (
    <ul className="mt-2 grid gap-0.5 text-xs">
      {shown.map((d) => (
        <li key={`${d.where}|${d.dimension}`} className="flex flex-wrap items-center gap-1.5">
          <span className="text-muted-foreground">
            {dimensionLabel(d.dimension)}
            {d.where !== "standard" && ` (${d.where})`}
          </span>
          <span className="font-mono">{d.before === null ? "none" : money(d.before)}</span>
          <ArrowRightIcon className="size-3" aria-label="to" />
          <span className="font-mono font-medium">{d.after === null ? "none" : money(d.after)}</span>
          {d.before !== null && d.after !== null && <Direction before={d.before} after={d.after} />}
        </li>
      ))}
      {limit && diffs.length > limit && <li className="text-muted-foreground">and {diffs.length - limit} more</li>}
    </ul>
  );
}

function Direction({ before, after }: { before: string; after: string }) {
  const up = Number(after) > Number(before);
  return (
    <span className={up ? "text-red-700 dark:text-red-400" : "text-emerald-700 dark:text-emerald-400"}>
      {up ? "▲ up" : "▼ down"}
    </span>
  );
}
