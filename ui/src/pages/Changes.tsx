import { Link } from "react-router";

import { useApi, type ApiRequest, type ChangeList, type ProviderList } from "@/api/client";
import { ApiCall } from "@/components/ApiCall";
import { ErrorNotice } from "@/components/ErrorNotice";
import { Field, Select } from "@/components/Field";
import { Loading } from "@/components/Loading";
import { PageHeader } from "@/components/PageHeader";
import { PriceChange } from "@/components/PriceChange";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatDateTime, formatDay, KIND_LABEL, providerLabel } from "@/lib/format";
import { diffCards } from "@/lib/prices";
import { useParam, useSetParams } from "@/lib/useParam";

const PAGE = 50;

export function ChangesPage() {
  const [provider] = useParam("provider");
  const [kind] = useParam("kind");
  const [before, setBefore] = useParam("before");
  const setParams = useSetParams();
  const providers = useApi<ProviderList>({ method: "GET", path: "/v1/providers" });
  const request: ApiRequest = {
    method: "GET",
    path: "/v1/changes",
    query: { provider, kind, before, order: "desc", limit: PAGE },
  };
  const q = useApi<ChangeList>(request);

  return (
    <div>
      <PageHeader
        title="Changes"
        description="What changed in the providers' own pages, newest first: each time Weathertop reads a page and its prices differ from the last read. To follow the feed from code, read it oldest first and pass the last id you saw as `after`."
      >
        <Field label="Provider">
          <Select value={provider} onChange={(e) => setParams({ provider: e.target.value, before: "" })}>
            <option value="">All providers</option>
            {providers.data?.providers.map((p) => (
              <option key={p.id} value={p.id}>{p.name}</option>
            ))}
          </Select>
        </Field>
        <Field label="Kind">
          <Select value={kind} onChange={(e) => setParams({ kind: e.target.value, before: "" })}>
            <option value="">All kinds</option>
            {Object.entries(KIND_LABEL).map(([k, label]) => (
              <option key={k} value={k}>{label}</option>
            ))}
          </Select>
        </Field>
      </PageHeader>

      {q.isPending ? (
        <Loading rows={8} />
      ) : q.isError ? (
        <ErrorNotice error={q.error} />
      ) : q.data.changes.length === 0 ? (
        <p className="rounded-lg border p-6 text-sm text-muted-foreground">
          No changes{provider || kind ? " match these filters" : " seen yet"}. A provider's first read sets the baseline;
          changes appear from its next read on. Announced future prices are on the{" "}
          <Link className="text-primary hover:underline" to="/">overview</Link> under "Coming up".
        </p>
      ) : (
        <ol className="grid grid-cols-1 gap-3">
          {q.data.changes.map((c) => (
            <li key={c.id} className="rounded-lg border p-4 text-sm">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <div className="flex flex-wrap items-baseline gap-2">
                  <Badge variant="outline">{KIND_LABEL[c.kind] ?? c.kind}</Badge>
                  {c.model && (
                    <Link className="font-medium hover:underline" to={`/providers/${c.provider}/models/${encodeURIComponent(c.model)}`}>
                      {c.model}
                    </Link>
                  )}
                  <span className="text-muted-foreground">{providerLabel(c.provider)}</span>
                </div>
                <span className="text-xs text-muted-foreground">
                  #{c.id} · seen {formatDateTime(c.detected_at)} · effective {formatDay(c.effective_from)}
                </span>
              </div>
              <PriceChange diffs={diffCards(c.before as never, c.after as never)} />
            </li>
          ))}
        </ol>
      )}
      <div className="mt-4 flex flex-wrap items-center gap-3">
        {before && <Button variant="outline" size="sm" onClick={() => setBefore("")}>Newest</Button>}
        {q.data?.next_before && (
          <Button variant="outline" size="sm" onClick={() => setBefore(String(q.data.next_before))}>
            Older
          </Button>
        )}
      </div>
      <div className="mt-4">
        <ApiCall request={request} response={q.data} />
      </div>
    </div>
  );
}
