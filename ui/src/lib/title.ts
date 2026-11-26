import { useEffect } from "react";

/** Sets the browser tab's title to "Weathertop | <page>" while the page is shown. */
export function usePageTitle(page: string) {
  useEffect(() => {
    document.title = `Weathertop | ${page}`;
  }, [page]);
}
