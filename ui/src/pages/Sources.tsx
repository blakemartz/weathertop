import { useApi, type ApiRequest, type Drift, type SourceList } from "@/api/client";
import { ApiCall } from "@/components/ApiCall";
import { ErrorNotice } from "@/components/ErrorNotice";
import { Loading } from "@/components/Loading";
import { PageHeader } from "@/components/PageHeader";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { dimensionLabel, formatDateTime, fromNow, money, providerLabel, SOURCE_ROLE } from "@/lib/format";

const SOURCES: ApiRequest = { method: "GET", path: "/v1/sources" };
const BACKEND_NAMES = { postgresql: "PostgreSQL", sqlite: "SQLite", memory: "In memory" } as const;
const DRIFT: ApiRequest = { method: "GET", path: "/v1/drift" };

export function SourcesPage() {
  const q = useApi<SourceList>(SOURCES, { refetchInterval: 60_000 });
  const drift = useApi<Drift>(DRIFT);
  return (
    <div className="grid grid-cols-1 gap-8">
      <PageHeader
        title="Sources"
        description="Where the prices come from and how healthy each source is. Official sources are the providers' own pricing pages. genai-prices, a third-party dataset, fills in history from before them and stands in while one can't be read; LiteLLM is only cross-checked."
      />
      {q.isPending ? (
        <Loading rows={8} />
      ) : q.isError ? (
        <ErrorNotice error={q.error} />
      ) : (
        <>
          <div className="rounded-lg border">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Source</TableHead>
                  <TableHead>Role</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead className="text-right">Records</TableHead>
                  <TableHead>Loaded</TableHead>
                  <TableHead>Last tried</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {q.data.sources.map((s) => (
                  <TableRow key={s.id} className="align-top">
                    <TableCell className="max-w-96">
                      <div className="font-medium">{s.id}</div>
                      <div className="truncate text-xs text-muted-foreground" title={s.url}>{s.url}</div>
                      {s.last_error && <p className="mt-1 text-xs whitespace-normal text-destructive">{s.last_error}</p>}
                      {s.warnings && s.warnings.length > 0 && (
                        <details className="mt-1 text-xs">
                          <summary className="cursor-pointer text-muted-foreground">{s.warnings.length} warning(s) from the page</summary>
                          <ul className="mt-1 list-disc pl-4 whitespace-normal text-muted-foreground">
                            {s.warnings.map((w) => <li key={w}>{w}</li>)}
                          </ul>
                        </details>
                      )}
                    </TableCell>
                    <TableCell><Badge variant="outline" title={SOURCE_ROLE[s.role]?.title}>{SOURCE_ROLE[s.role]?.label ?? s.role}</Badge></TableCell>
                    <TableCell>
                      {s.last_error ? (
                        <Badge variant="destructive">{s.loaded_at ? "Failing, last good kept" : "Failing"}</Badge>
                      ) : s.loaded_at ? (
                        <Badge variant="secondary">OK</Badge>
                      ) : (
                        <Badge variant="outline">Not loaded</Badge>
                      )}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{s.records ?? "—"}</TableCell>
                    <TableCell className="text-xs whitespace-nowrap" title={formatDateTime(s.loaded_at)}>{fromNow(s.loaded_at)}</TableCell>
                    <TableCell className="text-xs whitespace-nowrap" title={formatDateTime(s.last_attempt_at)}>{fromNow(s.last_attempt_at)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <Card>
            <CardHeader>
              <CardTitle className="text-base">The store</CardTitle>
            </CardHeader>
            <CardContent className="grid grid-cols-1 gap-1 text-sm">
              <p>
                <Badge variant={q.data.store.open ? "secondary" : q.data.store.backend === "memory" ? "outline" : "destructive"}>
                  {q.data.store.backend === "memory" ? "In memory" : q.data.store.open ? "Connected" : "Unreachable"}
                </Badge>{" "}
                <span className="break-all text-muted-foreground">
                  {q.data.store.backend === "memory"
                    ? "no database configured: history since the service started"
                    : (q.data.store.url ?? BACKEND_NAMES[q.data.store.backend])}
                </span>
              </p>
              <p className="text-muted-foreground">
                {q.data.store.snapshots} distinct results recorded, {q.data.store.changes} changes
                {q.data.store.pending_writes > 0 && `, ${q.data.store.pending_writes} writes waiting`}
                {q.data.store.restored_at && `; history restored ${fromNow(q.data.store.restored_at)}`}.
              </p>
              {q.data.store.last_error && <p className="text-xs text-destructive">{q.data.store.last_error}</p>}
            </CardContent>
          </Card>
        </>
      )}
      <ApiCall request={SOURCES} response={q.data} />

      <section className="grid grid-cols-1 gap-3" aria-labelledby="drift">
        <h2 id="drift" className="text-lg font-semibold">Where others disagree</h2>
        <p className="max-w-3xl text-sm text-muted-foreground">
          genai-prices and LiteLLM compared with the providers' own prices today. A disagreement usually means a
          community dataset hasn't caught up; it doesn't change what Weathertop serves.
        </p>
        {drift.isPending ? (
          <Loading rows={4} />
        ) : drift.isError ? (
          <ErrorNotice error={drift.error} />
        ) : (
          <>
            <p className="text-sm text-muted-foreground">
              Compared:{" "}
              {Object.entries(drift.data.compared).map(([k, n]) => `${k} ${n}`).join(", ")}. {drift.data.disagreements.length} disagreements.
            </p>
            <div className="max-h-[32rem] overflow-auto rounded-lg border">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Model</TableHead>
                    <TableHead>Price</TableHead>
                    <TableHead className="text-right">Provider's page</TableHead>
                    <TableHead className="text-right">Theirs</TableHead>
                    <TableHead>Source</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {drift.data.disagreements.map((d, i) => (
                    <TableRow key={i}>
                      <TableCell>
                        <div className="font-medium">{d.model}</div>
                        <div className="text-xs text-muted-foreground">{providerLabel(d.provider)}</div>
                      </TableCell>
                      <TableCell className="text-xs">
                        {dimensionLabel(d.dimension)}
                        {d.above_input_tokens ? ` above ${d.above_input_tokens.toLocaleString()}` : ""}
                      </TableCell>
                      <TableCell className="text-right font-mono">{d.kind === "missing" ? "none" : money(d.ours)}</TableCell>
                      <TableCell className="text-right font-mono">{money(d.theirs)}</TableCell>
                      <TableCell className="text-xs text-muted-foreground">{d.source}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </>
        )}
        <ApiCall request={DRIFT} response={drift.data} />
      </section>
    </div>
  );
}
