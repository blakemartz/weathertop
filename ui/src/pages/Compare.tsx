import { PlusIcon, XIcon } from "lucide-react";
import { useState } from "react";
import { useSearchParams } from "react-router";
import { Bar, BarChart, CartesianGrid, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { useApi, type ApiRequest, type EstimateRequest, type EstimateResponse, type ModelList, type ProviderList } from "@/api/client";
import { ApiCall } from "@/components/ApiCall";
import { ErrorNotice } from "@/components/ErrorNotice";
import { Field, Select, TextInput } from "@/components/Field";
import { Loading } from "@/components/Loading";
import { PageHeader } from "@/components/PageHeader";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { CONTEXTS } from "@/lib/contexts";
import { dimensionLabel, money, plot, providerLabel, todayUtc } from "@/lib/format";
import { useParam } from "@/lib/useParam";

const DEFAULT = ["anthropic:claude-opus-4-6", "google-vertex:claude-opus-4-6", "openai:gpt-4o"];
const BUCKETS = ["input_tokens", "cache_read_tokens", "output_tokens"] as const;
const MAX_MODELS = 6;

export function ComparePage() {
  const [params, setParams] = useSearchParams();
  const picked = params.getAll("m").length ? params.getAll("m") : DEFAULT;
  const [input, setInput] = useParam("input", "10000000");
  const [cached, setCached] = useParam("cached", "0");
  const [output, setOutput] = useParam("output", "2000000");
  const [context, setContext] = useParam("context", "0");
  const [day, setDay] = useParam("as_of");

  function setModels(next: string[]) {
    setParams((current) => {
      const p = new URLSearchParams(current);
      p.delete("m");
      next.forEach((m) => p.append("m", m));
      return p;
    }, { replace: true });
  }

  const usage = { input_tokens: Number(input) || 0, cache_read_tokens: Number(cached) || 0, output_tokens: Number(output) || 0 };
  const body: EstimateRequest = {
    items: picked.map((ref) => {
      const [provider = "", ...rest] = ref.split(":");
      return {
        id: ref,
        provider,
        model: rest.join(":"),
        timestamp: day || todayUtc(),
        usage: Object.fromEntries(Object.entries(usage).filter(([, v]) => v > 0)),
        price_context: CONTEXTS[Number(context)]?.value ?? null,
      };
    }),
  };
  const request: ApiRequest = { method: "POST", path: "/v1/estimates", body };
  const q = useApi<EstimateResponse>(picked.length ? request : null);

  const chart = (q.data?.items ?? []).map((i) => ({
    name: `${i.matched_model ?? i.model} (${providerLabel(i.provider)})`,
    total: plot(i.total),
    text: i.total,
  }));

  return (
    <div className="grid grid-cols-1 gap-6">
      <PageHeader
        title="Compare"
        description="The same workload priced on several models, at the list prices of one day. The same model can cost differently by provider: Claude through Vertex AI is priced by Google."
      />
      <div className="grid grid-cols-1 gap-4 rounded-lg border p-4">
        <div className="flex flex-wrap items-end gap-3">
          {(
            [
              ["Input tokens", input, setInput],
              ["Cached input tokens", cached, setCached],
              ["Output tokens", output, setOutput],
            ] as const
          ).map(([label, value, set]) => (
            <Field key={label} label={label}>
              <TextInput className="w-40" inputMode="numeric" value={value} onChange={(e) => set(e.target.value.replace(/\D/g, ""))} />
            </Field>
          ))}
          <Field label="Price variant">
            <Select value={context} onChange={(e) => setContext(e.target.value)}>
              {CONTEXTS.map((c, i) => <option key={c.label} value={i}>{c.label}</option>)}
            </Select>
          </Field>
          <Field label="As of (UTC)">
            <TextInput type="date" value={day} onChange={(e) => setDay(e.target.value)} />
          </Field>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {picked.map((m) => (
            <span key={m} className="inline-flex items-center gap-1 rounded-full border bg-muted/40 py-1 pr-1 pl-3 text-sm">
              {m.replace(":", " · ")}
              <button type="button" className="rounded-full p-1 hover:bg-accent" aria-label={`Remove ${m}`} onClick={() => setModels(picked.filter((x) => x !== m))}>
                <XIcon className="size-3.5" aria-hidden="true" />
              </button>
            </span>
          ))}
          {picked.length < MAX_MODELS && <AddModel onAdd={(m) => !picked.includes(m) && setModels([...picked, m])} />}
        </div>
      </div>

      {q.isPending && picked.length ? (
        <Loading rows={4} />
      ) : q.isError ? (
        <ErrorNotice error={q.error} />
      ) : q.data ? (
        <>
          <div className="h-[calc(3rem*var(--n)+3rem)] w-full" style={{ ["--n" as string]: chart.length }} role="img" aria-label="Bar chart of the workload's cost on each model; the table below has the same figures">
            <ResponsiveContainer>
              <BarChart data={chart} layout="vertical" margin={{ left: 8, right: 64 }}>
                <CartesianGrid strokeDasharray="3 3" horizontal={false} stroke="var(--border)" />
                <XAxis type="number" tickFormatter={(v: number) => `$${v}`} tick={{ fontSize: 11 }} stroke="var(--muted-foreground)" />
                <YAxis type="category" dataKey="name" width={260} tick={{ fontSize: 12 }} stroke="var(--muted-foreground)" />
                <Tooltip formatter={(_v, _n, item) => [money((item.payload as { text: string }).text), "Cost"]} contentStyle={{ background: "var(--popover)", border: "1px solid var(--border)", borderRadius: 8, fontSize: 12 }} />
                <Bar dataKey="total" fill="var(--chart-1)" radius={[0, 4, 4, 0]} isAnimationActive={false}>
                  <LabelList dataKey="text" position="right" formatter={(v) => money(String(v))} style={{ fontSize: 12, fill: "var(--foreground)" }} />
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
          <div className="rounded-lg border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Model</TableHead>
                  {BUCKETS.map((b) => <TableHead key={b} className="text-right">{dimensionLabel(b)} / 1M</TableHead>)}
                  <TableHead className="text-right">Workload cost</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {q.data.items.map((i) => (
                  <TableRow key={i.id ?? i.model} className="align-top">
                    <TableCell>
                      <div className="font-medium">{i.matched_model ?? i.model}</div>
                      <div className="text-xs text-muted-foreground">{providerLabel(i.provider)}</div>
                      {i.error && <div className="text-xs text-destructive">{i.error.detail}</div>}
                      {i.warnings?.map((w) => <div key={w} className="text-xs text-amber-700 dark:text-amber-400">{w}</div>)}
                    </TableCell>
                    {BUCKETS.map((b) => {
                      const line = i.lines?.find((l) => l.dimension === b);
                      return <TableCell key={b} className="text-right font-mono">{line ? money(line.unit_price) : "—"}</TableCell>;
                    })}
                    <TableCell className="text-right font-mono font-medium">{i.error ? "—" : money(i.total)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        </>
      ) : (
        <p className="text-sm text-muted-foreground">Add a model to compare.</p>
      )}
      <ApiCall request={request} response={q.data} />
    </div>
  );
}

function AddModel({ onAdd }: { onAdd: (ref: string) => void }) {
  const providers = useApi<ProviderList>({ method: "GET", path: "/v1/providers" });
  const [provider, setProvider] = useState("openai");
  const [model, setModel] = useState("");
  const models = useApi<ModelList>({ method: "GET", path: `/v1/providers/${provider}/models`, query: { include_deprecated: false } });
  return (
    <form
      className="flex flex-wrap items-center gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (model) onAdd(`${provider}:${model}`);
        setModel("");
      }}
    >
      <Select aria-label="Provider" value={provider} onChange={(e) => setProvider(e.target.value)}>
        {providers.data?.providers.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
      </Select>
      <TextInput aria-label="Model" list="compare-models" placeholder="Model" value={model} onChange={(e) => setModel(e.target.value)} />
      <datalist id="compare-models">
        {models.data?.models.map((m) => <option key={m.id} value={m.id}>{m.name ?? m.id}</option>)}
      </datalist>
      <Button type="submit" variant="outline" size="sm" disabled={!model}>
        <PlusIcon aria-hidden="true" /> Add
      </Button>
    </form>
  );
}
