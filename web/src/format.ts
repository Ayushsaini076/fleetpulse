export function fmtDuration(seconds: number | null | undefined): string {
  if (seconds == null) return "—";
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  if (s < 3600) return `${Math.floor(s / 60)} min${s % 60 && s < 600 ? ` ${s % 60} s` : ""}`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ${Math.floor((s % 3600) / 60)} min`;
  return `${(s / 86400).toFixed(1)} days`;
}

export function fmtAgo(seconds: number | null | undefined): string {
  return seconds == null ? "—" : `${fmtDuration(seconds)} ago`;
}

export function secondsSince(iso: string | null, now = Date.now()): number | null {
  return iso ? (now - Date.parse(iso)) / 1000 : null;
}

const timeFmt = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const hmFmt = new Intl.DateTimeFormat(undefined, { hour: "2-digit", minute: "2-digit" });
const dateTimeFmt = new Intl.DateTimeFormat(undefined, {
  month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit",
});

export const fmtTime = (t: number | string) => timeFmt.format(typeof t === "string" ? Date.parse(t) : t);
export const fmtHM = (t: number) => hmFmt.format(t);
export const fmtDateTime = (t: number | string) => dateTimeFmt.format(typeof t === "string" ? Date.parse(t) : t);

export const fmtTemp = (v: number | null | undefined) => (v == null ? "—" : `${v.toFixed(1)} °C`);
export const fmtPct = (v: number | null | undefined) => (v == null ? "—" : `${v.toFixed(0)}%`);
