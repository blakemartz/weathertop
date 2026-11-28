import { PlayIcon } from "lucide-react";
import { useState } from "react";

import { send } from "@/api/client";
import { snippet, type SnippetLanguage } from "@/api/snippets";
import { CodeBlock } from "@/components/ApiCall";
import { ErrorNotice } from "@/components/ErrorNotice";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

import { example, type ExampleName } from "./examples";

const LANGS: { id: SnippetLanguage; label: string }[] = [
  { id: "curl", label: "curl" },
  { id: "python", label: "Python" },
  { id: "typescript", label: "TypeScript" },
];

/** A code sample from examples.json, in three languages, with "Run it" against this server. */
export function Example({ name }: { name: ExampleName }) {
  const req = example(name);
  const [result, setResult] = useState<{ body?: unknown; error?: unknown } | null>(null);
  const [running, setRunning] = useState(false);

  async function run() {
    setRunning(true);
    try {
      setResult({ body: await send(req) });
    } catch (error) {
      setResult({ error });
    } finally {
      setRunning(false);
    }
  }

  return (
    <div className="not-prose my-4 grid min-w-0 grid-cols-1 gap-2 rounded-lg border bg-muted/30 p-3">
      <Tabs defaultValue="curl" className="w-full min-w-0">
        <div className="flex items-center justify-between gap-2">
          <TabsList>
            {LANGS.map((l) => (
              <TabsTrigger key={l.id} value={l.id}>{l.label}</TabsTrigger>
            ))}
          </TabsList>
          <Button size="sm" onClick={run} disabled={running}>
            <PlayIcon aria-hidden="true" /> {running ? "Running…" : "Run it"}
          </Button>
        </div>
        {LANGS.map((l) => (
          <TabsContent key={l.id} value={l.id} className="mt-2">
            <CodeBlock code={snippet(req, l.id)} />
          </TabsContent>
        ))}
      </Tabs>
      {result?.error !== undefined && <ErrorNotice error={result.error} title="The call failed" />}
      {result?.body !== undefined && (
        <div className="grid grid-cols-1 gap-1">
          <p className="text-xs font-medium text-muted-foreground">Response</p>
          <CodeBlock code={JSON.stringify(result.body, null, 2).slice(0, 12_000)} />
        </div>
      )}
    </div>
  );
}
