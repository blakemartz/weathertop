import { QueryClient } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter } from "react-router";

import { App } from "@/app/App";
import { makeQueryClient } from "@/app/query-client";
import { routes } from "@/app/routes";

/** The whole app at `path`, with a fresh query cache and no retries (a failure shows at once). */
export function renderApp(path: string) {
  const client: QueryClient = makeQueryClient();
  client.setDefaultOptions({ queries: { retry: false } });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const user = userEvent.setup();
  return { user, router, client, ...render(<App router={router} client={client} />) };
}
