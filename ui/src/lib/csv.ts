// CSV in and out for estimate batches (the Estimate page). RFC 4180: quoted fields, doubled quotes, CRLF or LF.
import type { EstimateItem, EstimateRequest } from "@/api/client";

export function parseCsv(text: string): string[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let field = "";
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') {
        field += '"';
        i++;
      } else if (c === '"') quoted = false;
      else field += c;
    } else if (c === '"') quoted = true;
    else if (c === ",") {
      row.push(field);
      field = "";
    } else if (c === "\n" || c === "\r") {
      if (c === "\r" && text[i + 1] === "\n") i++;
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
    } else field += c;
  }
  if (field !== "" || row.length) {
    row.push(field);
    rows.push(row);
  }
  return rows.filter((r) => r.some((f) => f.trim() !== ""));
}

function quote(value: unknown): string {
  const s = value === null || value === undefined ? "" : String(value);
  return /[",\r\n]/.test(s) ? `"${s.replaceAll('"', '""')}"` : s;
}

export function toCsv(rows: unknown[][]): string {
  return rows.map((r) => r.map(quote).join(",")).join("\r\n") + "\r\n";
}

/** Columns that select price variants (`price_context`), as the API's variant keys. */
export const CONTEXT_COLUMNS = ["processing", "service_tier", "speed", "region", "plan"] as const;
const ITEM_COLUMNS = new Set(["id", "provider", "model", "timestamp", "context_tokens", ...CONTEXT_COLUMNS]);

export const TEMPLATE = toCsv([
  ["id", "provider", "model", "timestamp", "input_tokens", "cache_read_tokens", "output_tokens", "processing"],
  ["team-a-1", "anthropic", "claude-opus-4-6", "2026-11-01", "1200000", "4000000", "300000", ""],
  ["team-b-7", "google-vertex", "publishers/anthropic/models/claude-opus-4-6@20260301", "2026-11-02", "800000", "0", "120000", ""],
  ["team-c-2", "openai", "gpt-4o-2024-08-06", "2026-10-15", "5000000", "1000000", "900000", "batch"],
]);

export interface ParsedBatch {
  request: EstimateRequest;
  errors: string[];
}

/** A CSV with a header row: id, provider, model, timestamp, the price-context columns, and any usage key
 * (GET /v1/dimensions). Each other column is a usage bucket. */
export function batchFromCsv(text: string): ParsedBatch {
  const rows = parseCsv(text);
  const errors: string[] = [];
  if (rows.length < 2) return { request: { items: [] }, errors: ["The CSV needs a header row and at least one record."] };
  const header = (rows[0] ?? []).map((h) => h.trim());
  for (const required of ["provider", "model"]) {
    if (!header.includes(required)) errors.push(`The header has no "${required}" column.`);
  }
  const items: EstimateRequest["items"] = [];
  rows.slice(1).forEach((row, n) => {
    const line = n + 2;
    const get = (name: string) => row[header.indexOf(name)]?.trim() ?? "";
    const usage: Record<string, number> = {};
    const context: Record<string, string> = {};
    header.forEach((h, i) => {
      const value = row[i]?.trim() ?? "";
      if (!h || value === "") return;
      if ((CONTEXT_COLUMNS as readonly string[]).includes(h)) context[h] = value;
      else if (!ITEM_COLUMNS.has(h)) {
        if (!/^\d+$/.test(value)) errors.push(`Line ${line}: ${h} is "${value}", not a whole number.`);
        else usage[h] = Number(value);
      }
    });
    const contextTokens = get("context_tokens");
    items.push({
      id: get("id") || `line ${line}`,
      provider: get("provider"),
      model: get("model"),
      timestamp: get("timestamp") || null,
      usage,
      price_context: Object.keys(context).length ? context : null,
      context_tokens: contextTokens ? Number(contextTokens) : null,
    });
  });
  return { request: { items }, errors };
}

export function resultsCsv(items: EstimateItem[]): string {
  return toCsv([
    ["id", "provider", "model", "matched_model", "rate_date", "total_usd", "unpriced", "warnings", "error"],
    ...items.map((i) => [
      i.id,
      i.provider,
      i.model,
      i.matched_model,
      i.rate_date,
      i.total,
      (i.unpriced ?? []).join(" "),
      (i.warnings ?? []).join(" | "),
      i.error ? `${i.error.code}: ${i.error.detail}` : "",
    ]),
  ]);
}
