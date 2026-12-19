// Types and fetchers for the FleetPulse API.

export type Condition = "overheat" | "offline" | "warm" | "ok";
export type Level = "critical" | "serious" | "warning" | "info" | "good";

export interface Device {
  device_id: string;
  last_seen: string;
  status: "online" | "offline";
  battery: { soc: number | null; temp_c: number | null };
  gps: { lat: number | null; lon: number | null };
  last_seen_ago_s: number;
  latest_ts: string | null;
  condition: Condition;
  open_alert: { alert_id: number; opened_at: string; max_temp_c: number; duration_s: number } | null;
}

export interface Finding {
  level: Level;
  title: string;
  detail: string;
}

export interface DeviceDetail extends Device {
  health: Finding[];
  counters: { stored: number; duplicates: number; out_of_order: number; clock_suspect: number };
  first_seen: string;
}

export interface Alert {
  alert_id: number;
  device_id: string;
  status: "open" | "closed";
  opened_at: string;
  closed_at: string | null;
  max_temp_c: number;
  duration_s: number;
  current_temp_c: number | null;
}

export interface Summary {
  total: number;
  online: number;
  offline: number;
  overheating: number;
  warm: number;
  rejected_last_hour: number;
  offline_after_s: number;
  server_now: string;
}

interface RawReading {
  ts: string;
  seq?: number;
  clock_suspect?: boolean;
  readings?: number;
  battery: { soc: number; temp_c: number; temp_c_max?: number };
  gps: { lat: number; lon: number };
}

/** One point on the detail charts; raw readings and bucketed averages share this shape. */
export interface Point {
  t: number;
  temp: number;
  tempMax: number;
  soc: number;
  lat: number;
  lon: number;
  readings: number;
  clockSuspect: boolean;
}

export interface Diagnostics {
  rejections_by_reason: Record<string, number>;
  recent_rejections: { received_at: string; reason: string; detail: string | null; raw_body: string }[];
  recent_messages_by_arrival: {
    seq: number;
    ts: string;
    device_ts: string;
    received_at: string;
    clock_suspect: boolean;
    temp_c: number;
  }[];
}

async function get<T>(path: string): Promise<T> {
  const res = await fetch(path, { headers: { accept: "application/json" } });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(body.detail ?? `${res.status} ${res.statusText}`);
  }
  return res.json() as Promise<T>;
}

const enc = encodeURIComponent;

export const api = {
  summary: () => get<Summary>("/summary"),
  devices: () => get<Device[]>("/devices?sort=severity"),
  device: (id: string) => get<DeviceDetail>(`/devices/${enc(id)}`),
  diagnostics: (id: string) => get<Diagnostics>(`/devices/${enc(id)}/diagnostics`),
  alerts: (q: { status?: "open" | "closed"; device_id?: string; limit?: number } = {}) => {
    const p = new URLSearchParams();
    if (q.status) p.set("status", q.status);
    if (q.device_id) p.set("device_id", q.device_id);
    if (q.limit) p.set("limit", String(q.limit));
    return get<Alert[]>(`/alerts?${p}`);
  },
  history: async (id: string, last: string, every?: string): Promise<Point[]> => {
    const p = new URLSearchParams({ last });
    if (every) p.set("every", every);
    const rows = await get<RawReading[]>(`/devices/${enc(id)}/telemetry?${p}`);
    return rows.map((r) => ({
      t: Date.parse(r.ts),
      temp: r.battery.temp_c,
      tempMax: r.battery.temp_c_max ?? r.battery.temp_c,
      soc: r.battery.soc,
      lat: r.gps.lat,
      lon: r.gps.lon,
      readings: r.readings ?? 1,
      clockSuspect: r.clock_suspect ?? false,
    }));
  },
};
