// A stand-in for the Weathertop API: routes "METHOD /path" to a reply, records each call.
import { vi } from "vitest";

type Reply = { status?: number; body?: unknown };
type Handler = (request: Request) => Reply | Promise<Reply>;

export function problem(status: number, code: string, detail: string): Reply {
  return { status, body: { type: "about:blank", title: code, status, code, detail } };
}

export function mockBackend(routes: Record<string, Reply | Handler>) {
  const calls: Request[] = [];
  const fetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = input instanceof Request ? input : new Request(input, init);
    calls.push(request.clone());
    const url = new URL(request.url);
    const route = routes[`${request.method} ${url.pathname}`];
    if (!route) throw new Error(`unexpected call: ${request.method} ${url.pathname}`);
    const { status = 200, body } = typeof route === "function" ? await route(request) : route;
    const type = status >= 400 ? "application/problem+json" : "application/json";
    return new Response(body === undefined ? null : JSON.stringify(body), { status, headers: { "content-type": type } });
  });
  vi.stubGlobal("fetch", fetch);
  return { calls, routes };
}

export const META = { generated_at: "2026-11-17T04:00:00Z", sources: [{ id: "anthropic-docs", url: "x", loaded_at: "2026-11-17T03:00:00Z", sha256: "a" }] };

const price = (dimension: string, key: string, p: string) => ({ dimension, price_key: key, unit: "tokens", per: 1000000, price: p, tiers: [] });

export function version(from: string | null, input: string, output: string, status = "current") {
  return {
    effective_from: from, effective_to: null, status, basis: from ? "observed" : "unknown", source: "anthropic-docs",
    prices: [price("input_tokens", "input_mtok", input), price("output_tokens", "output_mtok", output)],
    variants: [{ when: { processing: "batch" }, prices: [price("input_tokens", "input_mtok", "2.5")] }],
  };
}

export function rateCard(model: string, input = "5", output = "25") {
  return {
    provider: "anthropic", model, model_name: model.toUpperCase(), requested: null, as_of: "2026-11-17", deprecated: false,
    retires_on: null, context_window: 200000, source: "anthropic-docs", source_url: "https://example.test/pricing.md",
    notes: [], price_comments: null, version: version("2026-11-17", input, output),
  };
}

export const PROVIDERS = {
  providers: [
    { id: "anthropic", name: "Anthropic", pricing_urls: [], models: 21, sources: ["anthropic-docs"], fallback: false, warnings: [] },
    { id: "google", name: "Google Gemini API", pricing_urls: [], models: 34, sources: ["genai-prices"], fallback: true, warnings: ["w"] },
  ],
  meta: META,
};
