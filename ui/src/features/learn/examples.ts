import type { ApiRequest } from "@/api/client";

import examples from "./examples.json";

export type ExampleName = Exclude<keyof typeof examples, "_comment">;

export function example(name: ExampleName): ApiRequest {
  const { method, path, query, body } = examples[name] as ApiRequest & { expect_status?: number };
  return { method, path, query, body };
}
