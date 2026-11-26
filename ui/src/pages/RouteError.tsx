import { useRouteError } from "react-router";

import { ErrorNotice } from "@/components/ErrorNotice";

/** A page that threw: the error inside the layout, so the navigation stays. */
export function RouteError() {
  return <ErrorNotice error={useRouteError()} title="This page failed to load" />;
}
