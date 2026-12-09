// Display helpers. Money arrives as decimal strings ("2.5", "0.000125") and is formatted as text, never through a
// float, so what's shown is exactly what the API said (docs/ui.md: money is never computed in the browser).

/** "$2.50", "$0.000125", "$1,234.5678": at least two decimals, never rounded. */
export function money(value: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  let s = String(value).trim();
  if (/e/i.test(s)) s = Number(s).toFixed(12).replace(/0+$/, ""); // "1E+1" from the API's Decimal: rare
  const negative = s.startsWith("-");
  if (negative) s = s.slice(1);
  const [whole = "0", fraction = ""] = s.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  const frac = fraction.padEnd(2, "0");
  return `${negative ? "-" : ""}$${grouped}.${frac}`;
}

/** The number a chart draws (pixels only; tooltips show the string). */
export function plot(value: string | null | undefined): number | null {
  if (value === null || value === undefined || value === "") return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

/** "1M tokens", "1K requests", "1 second". */
export function perUnit(per: number, unit: string): string {
  const scale = per >= 1_000_000 ? `${per / 1_000_000}M` : per >= 1000 ? `${per / 1000}K` : String(per);
  const plural = per === 1 ? unit.replace(/s$/, "") : unit;
  return `${scale} ${plural}`;
}

const DIMENSIONS: Record<string, string> = {
  input_tokens: "Input",
  output_tokens: "Output",
  cache_read_tokens: "Cached input",
  cache_write_tokens: "Cache write",
  cache_write_5m_tokens: "Cache write (5 min)",
  cache_write_1h_tokens: "Cache write (1 h)",
  input_audio_tokens: "Audio input",
  output_audio_tokens: "Audio output",
  cache_audio_read_tokens: "Cached audio input",
  input_image_tokens: "Image input",
  output_image_tokens: "Image output",
  web_searches: "Web search",
  requests: "Requests",
  credits: "Credits",
};

/** "cache_read_tokens" -> "Cached input"; an unknown dimension as words. */
export function dimensionLabel(dimension: string): string {
  return DIMENSIONS[dimension] ?? dimension.replaceAll("_", " ").replace(/^\w/, (c) => c.toUpperCase());
}

const PROVIDERS: Record<string, string> = {
  openai: "OpenAI",
  anthropic: "Anthropic",
  google: "Gemini API",
  "google-vertex": "Vertex AI",
  "github-copilot": "GitHub Copilot",
  devin: "Devin",
  xai: "xAI",
  typesafe: "TypeSafe",
  tavily: "Tavily",
};

export function providerLabel(id: string): string {
  return PROVIDERS[id] ?? id;
}

const dateFormat = new Intl.DateTimeFormat("en-US", { year: "numeric", month: "short", day: "numeric", timeZone: "UTC" });
const dateTimeFormat = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" });

/** A UTC day ("2026-12-01") as "Dec 1, 2026". Prices change on UTC days, so this never shifts by a time zone. */
export function formatDay(iso: string | null | undefined, missing = "—"): string {
  return iso ? dateFormat.format(new Date(`${iso.slice(0, 10)}T00:00:00Z`)) : missing;
}

export function formatDateTime(iso: string | null | undefined): string {
  return iso ? dateTimeFormat.format(new Date(iso)) : "—";
}

const relative = new Intl.RelativeTimeFormat("en", { numeric: "auto" });

/** "3 hours ago", "in 5 days"; "never" for no time. */
export function fromNow(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return "never";
  const seconds = (new Date(iso).getTime() - now) / 1000;
  const units: [Intl.RelativeTimeFormatUnit, number][] = [
    ["year", 365 * 86400],
    ["month", 30 * 86400],
    ["day", 86400],
    ["hour", 3600],
    ["minute", 60],
  ];
  for (const [unit, size] of units) {
    if (Math.abs(seconds) >= size) return relative.format(Math.round(seconds / size), unit);
  }
  return "just now";
}

/** Today as a UTC day, "2026-11-17". */
export function todayUtc(now: Date = new Date()): string {
  return now.toISOString().slice(0, 10);
}

export const BASIS_LABEL: Record<string, string> = {
  published: "Published by the provider",
  observed: "First seen on the provider's pricing page",
  secondary: "From genai-prices, a third-party dataset",
  unknown: "Start not recorded",
};

/** The basis in a word or two, for tables. */
export const BASIS_SHORT: Record<string, string> = {
  published: "published",
  observed: "first seen",
  secondary: "third-party",
  unknown: "start unknown",
};

/** A source's role (`/v1/sources`), in words. */
export const SOURCE_ROLE: Record<string, { label: string; title: string }> = {
  primary: { label: "Official", title: "The provider's own pricing page" },
  secondary: { label: "Third-party", title: "genai-prices: history before the official pages, and stand-in prices while one can't be read" },
  crosscheck: { label: "Cross-check", title: "Compared with the served prices, never served" },
};

export const KIND_LABEL: Record<string, string> = {
  model_added: "Model added",
  model_removed: "Model removed",
  price_changed: "Price changed",
  scheduled_added: "Price change announced",
  scheduled_removed: "Announced change withdrawn",
};
