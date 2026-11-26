import { lazy, Suspense } from "react";

import { Loading } from "@/components/Loading";

// The API reference is large: its own chunk, fetched only when the reference is opened.
const Reference = lazy(() => import("./Reference"));

export function LazyReference() {
  return (
    <Suspense fallback={<Loading label="Loading the API reference" />}>
      <Reference />
    </Suspense>
  );
}
