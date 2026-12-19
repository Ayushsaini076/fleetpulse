import { useEffect, useState } from "react";

/** Reads the chart colour tokens from CSS so SVG charts follow light/dark mode. */
const TOKENS = ["surface", "text", "text-secondary", "grid", "series-1", "critical", "critical-tint"] as const;
export type Colors = Record<(typeof TOKENS)[number], string>;

function read(): Colors {
  const cs = getComputedStyle(document.documentElement);
  return Object.fromEntries(TOKENS.map((t) => [t, cs.getPropertyValue(`--${t}`).trim()])) as Colors;
}

export function useColors(): Colors {
  const [c, setC] = useState<Colors>(read);
  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const on = () => setC(read());
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  return c;
}
