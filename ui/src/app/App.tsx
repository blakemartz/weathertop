import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";
import { useState, type ComponentProps } from "react";
import { createBrowserRouter, RouterProvider } from "react-router";

import { TooltipProvider } from "@/components/ui/tooltip";

import { makeQueryClient } from "./query-client";
import { routes } from "./routes";

type Router = ComponentProps<typeof RouterProvider>["router"];

/** The app; tests pass a memory router and their own query client. */
export function App({ router, client }: { router?: Router; client?: QueryClient }) {
  const [queryClient] = useState(() => client ?? makeQueryClient());
  const [appRouter] = useState(() => router ?? createBrowserRouter(routes));
  return (
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <RouterProvider router={appRouter} />
      </TooltipProvider>
    </QueryClientProvider>
  );
}
