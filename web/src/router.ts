import { useEffect, useState } from "react";

export type Route = { page: "fleet" } | { page: "bus"; id: string };

function parse(): Route {
  const m = window.location.hash.match(/^#\/bus\/(.+)$/);
  return m ? { page: "bus", id: decodeURIComponent(m[1]) } : { page: "fleet" };
}

/** Hash routes (#/bus/bus-017) so the dashboard never collides with API paths. */
export function useRoute(): Route {
  const [route, setRoute] = useState<Route>(parse);
  useEffect(() => {
    const on = () => {
      setRoute(parse());
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}

export const busHref = (id: string) => `#/bus/${encodeURIComponent(id)}`;
