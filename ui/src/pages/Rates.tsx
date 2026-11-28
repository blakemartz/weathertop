import { ArrowDownIcon, ArrowUpIcon } from "lucide-react";
import { useMemo } from "react";
import { Link } from "react-router";

import { useApi, type ApiRequest, type ProviderList, type RateCard, type RateCardList } from "@/api/client";
import { ApiCall } from "@/components/ApiCall";
import { ErrorNotice } from "@/components/ErrorNotice";
import { Checkbox, Field, Select, TextInput } from "@/components/Field";
import { Freshness } from "@/components/Freshness";
import { Loading } from "@/components/Loading";
import { PageHeader } from "@/components/PageHeader";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";
import { BASIS_LABEL, BASIS_SHORT, formatDay, money, providerLabel, todayUtc } from "@/lib/format";
import { component } from "@/lib/prices";
import { useParam, useSetParams } from "@/lib/useParam";

const COLUMNS = [
  { key: "input_tokens", label: "Input" },
  { key: "cache_read_tokens", label: "Cached input" },
  { key: "output_tokens", label: "Output" },
] as const;

type SortKey = "model" | "provider" | (typeof COLUMNS)[number]["key"] | "context";

function sortValue(card: RateCard, key: SortKey): string | number | null {
  if (key === "model") return card.model_name ?? card.model;
  if (key === "provider") return card.provider;
  if (key === "context") return card.context_window ?? null;
  const p = component(card.version.prices, key)?.price;
  return p === undefined ? null : Number(p);
}

interface SortState {
  sort: string;
  dir: string;
  onSort: (key: SortKey) => void;
}

function Head({ k, label, numeric, state }: { k: SortKey; label: string; numeric?: boolean; state: SortState }) {
  const active = state.sort === k;
  return (
    <TableHead className={numeric ? "text-right" : undefined} aria-sort={active ? (state.dir === "asc" ? "ascending" : "descending") : "none"}>
      <button type="button" onClick={() => state.onSort(k)} className="inline-flex items-center gap-1 hover:text-foreground">
        {label}
        {active && (state.dir === "asc" ? <ArrowUpIcon className="size-3" aria-hidden="true" /> : <ArrowDownIcon className="size-3" aria-hidden="true" />)}
      </button>
    </TableHead>
  );
}

export function RatesPage() {
  const [provider, setProvider] = useParam("provider");
  const [asOf, setAsOf] = useParam("as_of");
  const [search, setSearch] = useParam("q");
  const [deprecated, setDeprecated] = useParam("deprecated");
  const [sort] = useParam("sort", "provider");
  const [dir] = useParam("dir", "asc");
  const setParams = useSetParams();

  const providers = useApi<ProviderList>({ method: "GET", path: "/v1/providers" });
  const request: ApiRequest = {
    method: "GET",
    path: "/v1/rates",
    query: { provider, as_of: asOf, include_deprecated: deprecated === "1" },
  };
  const rates = useApi<RateCardList>(request);

  const rows = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const list = (rates.data?.rates ?? []).filter(
      (r) => !needle || r.model.toLowerCase().includes(needle) || (r.model_name ?? "").toLowerCase().includes(needle),
    );
    const key = sort as SortKey;
    const sign = dir === "desc" ? -1 : 1;
    return [...list].sort((a, b) => {
      const x = sortValue(a, key);
      const y = sortValue(b, key);
      if (x === null && y === null) return 0;
      if (x === null) return 1; // no price: always last
      if (y === null) return -1;
      const c = typeof x === "number" && typeof y === "number" ? x - y : String(x).localeCompare(String(y));
      return c * sign || a.model.localeCompare(b.model);
    });
  }, [rates.data, search, sort, dir]);

  function sortBy(key: SortKey) {
    // "provider" and "asc" are the defaults, so they're left out of the URL.
    const nextDir = sort === key && dir === "asc" ? "desc" : "asc";
    setParams({ sort: key === "provider" ? "" : key, dir: nextDir === "asc" ? "" : nextDir });
  }

  const sorting: SortState = { sort, dir, onSort: sortBy };

  return (
    <div>
      <PageHeader
        title="Rates"
        description={
          <>
            List prices in effect {asOf ? `on ${formatDay(asOf)}` : "today"}, per 1M tokens, from each provider's own pages.
            Pick a date to see the prices of a past day, or a scheduled one.
          </>
        }
      >
        <Field label="Provider">
          <Select value={provider} onChange={(e) => setProvider(e.target.value)}>
            <option value="">All providers</option>
            {providers.data?.providers.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Model">
          <TextInput type="search" placeholder="Search" value={search} onChange={(e) => setSearch(e.target.value)} />
        </Field>
        <Field label="As of (UTC)">
          <TextInput type="date" value={asOf} max="2099-12-31" onChange={(e) => setAsOf(e.target.value === todayUtc() ? "" : e.target.value)} />
        </Field>
        <Checkbox label="Deprecated" checked={deprecated === "1"} onChange={(e) => setDeprecated(e.target.checked ? "1" : "")} />
      </PageHeader>

      {rates.isPending ? (
        <Loading rows={12} />
      ) : rates.isError ? (
        <ErrorNotice error={rates.error} />
      ) : (
        <div className="grid grid-cols-1 gap-3">
          <div className="flex items-center justify-between text-sm text-muted-foreground">
            <span>
              {rows.length} of {rates.data.rates.length} models
            </span>
            <Freshness meta={rates.data.meta} />
          </div>
          <div className="rounded-lg border">
            <Table>
              <TableHeader>
                <TableRow>
                  <Head k="model" label="Model" state={sorting} />
                  <Head k="provider" label="Provider" state={sorting} />
                  {COLUMNS.map((c) => (
                    <Head key={c.key} k={c.key} label={c.label} numeric state={sorting} />
                  ))}
                  <Head k="context" label="Context" numeric state={sorting} />
                  <TableHead>Since</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((r) => (
                  <TableRow key={`${r.provider}/${r.model}`}>
                    <TableCell className="max-w-72">
                      <Link className="font-medium hover:underline" to={`/providers/${r.provider}/models/${encodeURIComponent(r.model)}${asOf ? `?as_of=${asOf}` : ""}`}>
                        {r.model_name ?? r.model}
                      </Link>
                      <div className="flex flex-wrap items-center gap-1 font-mono text-xs text-muted-foreground">
                        {r.model}
                        {r.deprecated && <Badge variant="outline">deprecated</Badge>}
                        {r.version.variants && r.version.variants.length > 0 && (
                          <Badge variant="secondary" title={r.version.variants.map((v) => Object.values(v.when).join("+")).join(", ")}>
                            {r.version.variants.length} variant{r.version.variants.length > 1 ? "s" : ""}
                          </Badge>
                        )}
                      </div>
                    </TableCell>
                    <TableCell className="text-muted-foreground">{providerLabel(r.provider)}</TableCell>
                    {COLUMNS.map((c) => {
                      const p = component(r.version.prices, c.key);
                      return (
                        <TableCell key={c.key} className="text-right font-mono tabular-nums">
                          {p ? (
                            <>
                              {money(p.price)}
                              {p.tiers && p.tiers.length > 0 && (
                                <Tooltip>
                                  <TooltipTrigger asChild>
                                    <sup className="ml-0.5 cursor-help text-primary" tabIndex={0} aria-label="has long-context tiers">
                                      ⁺
                                    </sup>
                                  </TooltipTrigger>
                                  <TooltipContent>
                                    {p.tiers.map((t) => `${money(t.price)} above ${t.above_input_tokens.toLocaleString()} input tokens`).join("; ")}
                                  </TooltipContent>
                                </Tooltip>
                              )}
                            </>
                          ) : (
                            <span className="text-muted-foreground">—</span>
                          )}
                        </TableCell>
                      );
                    })}
                    <TableCell className="text-right tabular-nums text-muted-foreground">
                      {r.context_window ? `${(r.context_window / 1000).toLocaleString()}K` : "—"}
                    </TableCell>
                    <TableCell className="text-xs whitespace-nowrap text-muted-foreground" title={BASIS_LABEL[r.version.basis]}>
                      {formatDay(r.version.effective_from, "earliest known")}
                      <div>{BASIS_SHORT[r.version.basis] ?? r.version.basis}</div>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </div>
      )}
      <div className="mt-4">
        <ApiCall request={request} response={rates.data} />
      </div>
    </div>
  );
}
