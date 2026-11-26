import type { PriceCard, PriceComponent, Version } from "@/api/client";

/** The headline dimensions, in the order tables show them. */
export const HEADLINE = ["input_tokens", "cache_read_tokens", "output_tokens"] as const;

// The order a rate card lists its prices in: input, then cached and cache writes, then output, then the rest.
const ORDER = ["input_tokens", "cache_read_tokens", "cache_write_tokens", "cache_write_5m_tokens", "cache_write_1h_tokens",
  "output_tokens", "output_reasoning_tokens"];

function rank(dimension: string): number {
  const i = ORDER.indexOf(dimension);
  return i === -1 ? ORDER.length + (dimension.startsWith("input") ? 0 : dimension.startsWith("output") ? 1 : 2) : i;
}

/** Prices in reading order (input before output), the rest by name. */
export function ordered<T extends { dimension: string }>(prices: T[] | undefined): T[] {
  return [...(prices ?? [])].sort((a, b) => rank(a.dimension) - rank(b.dimension) || a.dimension.localeCompare(b.dimension));
}

export function component(prices: PriceComponent[] | undefined, dimension: string): PriceComponent | undefined {
  return prices?.find((p) => p.dimension === dimension);
}

export function priceOf(version: Pick<Version, "prices"> | undefined, dimension: string): string | null {
  return component(version?.prices, dimension)?.price ?? null;
}

export interface PriceDiff {
  dimension: string;
  where: string; // "standard", or the variant's conditions: "processing: batch"
  before: string | null;
  after: string | null;
}

function whenLabel(when: Record<string, string>): string {
  return Object.entries(when)
    .map(([k, v]) => `${k.replaceAll("_", " ")}: ${v}`)
    .join(", ");
}

function flatten(card: PriceCard | null | undefined): Map<string, { dimension: string; where: string; price: string }> {
  const out = new Map<string, { dimension: string; where: string; price: string }>();
  if (!card) return out;
  for (const p of card.prices) out.set(`standard|${p.dimension}`, { dimension: p.dimension, where: "standard", price: p.price });
  for (const v of card.variants ?? []) {
    const where = whenLabel(v.when);
    for (const p of v.prices) out.set(`${where}|${p.dimension}`, { dimension: p.dimension, where, price: p.price });
  }
  return out;
}

/** What differs between two price cards, standard prices first. Prices compare as numbers ("2.50" = "2.5"). */
export function diffCards(before: PriceCard | null | undefined, after: PriceCard | null | undefined): PriceDiff[] {
  const a = flatten(before);
  const b = flatten(after);
  const keys = [...new Set([...a.keys(), ...b.keys()])];
  const out: PriceDiff[] = [];
  for (const key of keys) {
    const x = a.get(key);
    const y = b.get(key);
    if (x && y && Number(x.price) === Number(y.price)) continue;
    const ref = (x ?? y)!;
    out.push({ dimension: ref.dimension, where: ref.where, before: x?.price ?? null, after: y?.price ?? null });
  }
  return out.sort((p, q) => Number(p.where !== "standard") - Number(q.where !== "standard"));
}

export { whenLabel };
