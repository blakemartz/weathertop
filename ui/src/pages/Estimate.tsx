import { useMutation } from "@tanstack/react-query";
import { DownloadIcon, UploadIcon } from "lucide-react";
import { useState, type FormEvent } from "react";

import { send, useApi, type ApiRequest, type EstimateItem, type EstimateRequest, type EstimateResponse, type ModelList, type ProviderList } from "@/api/client";
import { ApiCall } from "@/components/ApiCall";
import { ErrorNotice } from "@/components/ErrorNotice";
import { Field, Select, TextInput } from "@/components/Field";
import { PageHeader } from "@/components/PageHeader";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { batchFromCsv, resultsCsv, TEMPLATE } from "@/lib/csv";
import { CONTEXTS } from "@/lib/contexts";
import { dimensionLabel, money, perUnit, todayUtc } from "@/lib/format";

const BUCKETS = ["input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens"] as const;

function download(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

function useEstimate() {
  return useMutation<EstimateResponse, Error, EstimateRequest>({
    mutationFn: (body) => send<EstimateResponse>({ method: "POST", path: "/v1/estimates", body }),
  });
}

export function EstimatePage() {
  return (
    <div>
      <PageHeader
        title="Estimate"
        description="The cost of usage at the list prices in effect on the day it happened. Usage is in disjoint buckets: each token in exactly one (send uncached input as input_tokens, cached input as cache_read_tokens)."
      />
      <Tabs defaultValue="one">
        <TabsList>
          <TabsTrigger value="one">One workload</TabsTrigger>
          <TabsTrigger value="batch">Batch (CSV)</TabsTrigger>
        </TabsList>
        <TabsContent value="one" className="mt-4">
          <OneWorkload />
        </TabsContent>
        <TabsContent value="batch" className="mt-4">
          <Batch />
        </TabsContent>
      </Tabs>
    </div>
  );
}

function OneWorkload() {
  const providers = useApi<ProviderList>({ method: "GET", path: "/v1/providers" });
  const [provider, setProvider] = useState("anthropic");
  const models = useApi<ModelList>({ method: "GET", path: `/v1/providers/${provider}/models`, query: { include_deprecated: false } });
  const [model, setModel] = useState("claude-opus-4-6");
  const [day, setDay] = useState(todayUtc());
  const [context, setContext] = useState(0);
  const [usage, setUsage] = useState<Record<string, string>>({ input_tokens: "1000000", output_tokens: "200000" });
  const estimate = useEstimate();

  const body: EstimateRequest = {
    items: [
      {
        id: "workload",
        provider,
        model,
        timestamp: day,
        usage: Object.fromEntries(Object.entries(usage).filter(([, v]) => v !== "" && Number(v) > 0).map(([k, v]) => [k, Number(v)])),
        price_context: CONTEXTS[context]?.value ?? null,
      },
    ],
  };
  const request: ApiRequest = { method: "POST", path: "/v1/estimates", body };
  const item = estimate.data?.items[0];

  function submit(e: FormEvent) {
    e.preventDefault();
    estimate.mutate(body);
  }

  return (
    <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
      <Card>
        <CardHeader>
          <CardTitle className="text-base">Workload</CardTitle>
        </CardHeader>
        <CardContent>
          <form className="grid grid-cols-1 gap-3" onSubmit={submit}>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <Field label="Provider">
                <Select value={provider} onChange={(e) => { setProvider(e.target.value); setModel(""); }}>
                  {providers.data?.providers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
                </Select>
              </Field>
              <Field label="Model">
                <TextInput list="estimate-models" value={model} onChange={(e) => setModel(e.target.value)} placeholder="Any id the model matches" required />
                <datalist id="estimate-models">
                  {models.data?.models.map((m) => <option key={m.id} value={m.id}>{m.name ?? m.id}</option>)}
                </datalist>
              </Field>
              <Field label="Date of the usage (UTC)">
                <TextInput type="date" value={day} onChange={(e) => setDay(e.target.value)} required />
              </Field>
              <Field label="Price variant">
                <Select value={context} onChange={(e) => setContext(Number(e.target.value))}>
                  {CONTEXTS.map((c, i) => <option key={c.label} value={i}>{c.label}</option>)}
                </Select>
              </Field>
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {BUCKETS.map((b) => (
                <Field key={b} label={`${dimensionLabel(b)} tokens`}>
                  <TextInput inputMode="numeric" pattern="\d*" value={usage[b] ?? ""} onChange={(e) => setUsage({ ...usage, [b]: e.target.value.replace(/\D/g, "") })} placeholder="0" />
                </Field>
              ))}
            </div>
            <Button type="submit" disabled={estimate.isPending || !model}>
              {estimate.isPending ? "Pricing…" : "Price it"}
            </Button>
          </form>
        </CardContent>
      </Card>
      <div className="grid grid-cols-1 content-start gap-4">
        {estimate.isError && <ErrorNotice error={estimate.error} />}
        {item && <ItemResult item={item} />}
        <ApiCall request={request} response={estimate.data} />
      </div>
    </div>
  );
}

function ItemResult({ item }: { item: EstimateItem }) {
  if (item.error) return <ErrorNotice error={new Error(item.error.detail)} title={item.error.code.replaceAll("_", " ")} />;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex flex-wrap items-baseline justify-between gap-2 text-base">
          <span>{item.matched_model}</span>
          <span className="text-2xl font-semibold tabular-nums">{money(item.total)}</span>
        </CardTitle>
        <p className="text-xs text-muted-foreground">
          At the rates of {item.rate_date}
          {item.version_effective_from ? `, in effect since ${item.version_effective_from}` : ""}.
        </p>
      </CardHeader>
      <CardContent className="grid grid-cols-1 gap-3">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Usage</TableHead>
              <TableHead className="text-right">Quantity</TableHead>
              <TableHead className="text-right">Rate</TableHead>
              <TableHead className="text-right">Cost</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {item.lines?.map((l) => (
              <TableRow key={l.dimension}>
                <TableCell>
                  {dimensionLabel(l.dimension)}
                  {l.priced_as !== l.dimension && <div className="text-xs text-muted-foreground">priced as {dimensionLabel(l.priced_as)}</div>}
                  {l.tier_above_input_tokens && <Badge variant="secondary" className="ml-1">long-context rate</Badge>}
                </TableCell>
                <TableCell className="text-right tabular-nums">{l.quantity.toLocaleString()}</TableCell>
                <TableCell className="text-right font-mono text-xs">{money(l.unit_price)} / {perUnit(l.per, "tokens")}</TableCell>
                <TableCell className="text-right font-mono">{money(l.cost)}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
        {item.warnings && item.warnings.length > 0 && (
          <ul className="list-disc pl-5 text-xs text-amber-700 dark:text-amber-400">
            {item.warnings.map((w) => <li key={w}>{w}</li>)}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

function Batch() {
  const [text, setText] = useState(TEMPLATE);
  const parsed = batchFromCsv(text);
  const estimate = useEstimate();
  const request: ApiRequest = { method: "POST", path: "/v1/estimates", body: parsed.request };

  async function load(file: File | undefined) {
    if (file) setText(await file.text());
  }

  return (
    <div className="grid grid-cols-1 gap-4">
      <p className="max-w-3xl text-sm text-muted-foreground">
        One usage record per row. Columns: <code>id</code>, <code>provider</code>, <code>model</code> (any id the model
        matches), <code>timestamp</code> (the day it happened), the price-variant columns <code>processing</code>,{" "}
        <code>service_tier</code>, <code>speed</code>, <code>region</code>, <code>plan</code>, and one column per usage
        bucket (<code>input_tokens</code>, <code>cache_read_tokens</code>, <code>output_tokens</code>, …). The server sets how many rows a
        batch can have. The file stays in your browser until you price it.
      </p>
      <div className="flex flex-wrap gap-2">
        <label className="inline-flex cursor-pointer items-center gap-2 rounded-md border px-3 py-1.5 text-sm hover:bg-accent">
          <UploadIcon className="size-4" aria-hidden="true" /> Open a CSV
          <input type="file" accept=".csv,text/csv" className="sr-only" onChange={(e) => load(e.target.files?.[0])} />
        </label>
        <Button variant="outline" size="sm" onClick={() => download("weathertop-template.csv", TEMPLATE)}>
          <DownloadIcon aria-hidden="true" /> Template
        </Button>
      </div>
      <label className="grid grid-cols-1 gap-1 text-xs font-medium text-muted-foreground">
        Records
        <textarea
          className="min-h-48 rounded-md border bg-background p-3 font-mono text-xs text-foreground"
          value={text}
          onChange={(e) => setText(e.target.value)}
          spellCheck={false}
        />
      </label>
      {parsed.errors.length > 0 && (
        <ul role="alert" className="list-disc pl-5 text-sm text-destructive">
          {parsed.errors.slice(0, 10).map((e) => <li key={e}>{e}</li>)}
        </ul>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <Button disabled={estimate.isPending || parsed.errors.length > 0 || parsed.request.items.length === 0} onClick={() => estimate.mutate(parsed.request)}>
          {estimate.isPending ? "Pricing…" : `Price ${parsed.request.items.length} record${parsed.request.items.length === 1 ? "" : "s"}`}
        </Button>
        {estimate.data && (
          <Button variant="outline" onClick={() => download("weathertop-estimate.csv", resultsCsv(estimate.data.items))}>
            <DownloadIcon aria-hidden="true" /> Download results
          </Button>
        )}
      </div>
      {estimate.isError && <ErrorNotice error={estimate.error} />}
      {estimate.data && (
        <Card>
          <CardHeader>
            <CardTitle className="flex flex-wrap items-baseline justify-between gap-2 text-base">
              <span>
                {estimate.data.items.length} records{estimate.data.errors > 0 && `, ${estimate.data.errors} not priced`}
              </span>
              <span className="text-2xl font-semibold tabular-nums">{money(estimate.data.total)}</span>
            </CardTitle>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Record</TableHead>
                  <TableHead>Model</TableHead>
                  <TableHead>Rates of</TableHead>
                  <TableHead className="text-right">Cost</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {estimate.data.items.map((i, n) => (
                  <TableRow key={`${i.id}-${n}`} className="align-top">
                    <TableCell>{i.id}</TableCell>
                    <TableCell>
                      <div>{i.matched_model ?? i.model}</div>
                      {i.error && <div className="text-xs text-destructive">{i.error.detail}</div>}
                      {i.warnings?.map((w) => <div key={w} className="text-xs text-amber-700 dark:text-amber-400">{w}</div>)}
                    </TableCell>
                    <TableCell className="text-xs">{i.rate_date ?? "—"}</TableCell>
                    <TableCell className="text-right font-mono">{i.error ? "—" : money(i.total)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}
      <ApiCall request={request} response={estimate.data} />
    </div>
  );
}
