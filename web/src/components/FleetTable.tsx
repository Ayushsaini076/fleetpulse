import { useMemo, useState } from "react";
import type { Device } from "../api";
import { fmtAgo, fmtDuration, fmtPct, fmtTemp } from "../format";
import { busHref } from "../router";
import { ConditionBadge } from "./Status";
import type { Filter } from "./SummaryTiles";

type SortKey = "severity" | "device_id" | "temp" | "soc" | "last_seen";
const SEVERITY = { overheat: 0, offline: 1, warm: 2, ok: 3 } as const;

export function matchesFilter(d: Device, f: Filter): boolean {
  if (f === "all") return true;
  if (f === "online") return d.status === "online";
  return d.condition === f;
}

interface Props {
  devices: Device[];
  filter: Filter;
  onFilter: (f: Filter) => void;
  query: string;
  onQuery: (q: string) => void;
}

const CHIPS: [Filter, string][] = [
  ["all", "All"],
  ["overheat", "Overheating"],
  ["offline", "Offline"],
  ["warm", "Warm"],
  ["online", "Online"],
];

export function FleetTable({ devices, filter, onFilter, query, onQuery }: Props) {
  const [sort, setSort] = useState<{ key: SortKey; asc: boolean }>({ key: "severity", asc: true });

  const rows = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = devices.filter((d) => matchesFilter(d, filter) && (!q || d.device_id.toLowerCase().includes(q)));
    const val = (d: Device): number | string => {
      switch (sort.key) {
        case "severity": return SEVERITY[d.condition] * 1000 - (d.battery.temp_c ?? 0);
        case "device_id": return d.device_id;
        case "temp": return d.battery.temp_c ?? -999;
        case "soc": return d.battery.soc ?? -1;
        case "last_seen": return d.last_seen_ago_s;
      }
    };
    return list.sort((a, b) => {
      const x = val(a), y = val(b);
      const c = x < y ? -1 : x > y ? 1 : a.device_id.localeCompare(b.device_id);
      return sort.asc ? c : -c;
    });
  }, [devices, filter, query, sort]);

  const th = (key: SortKey, label: string, cls = "") => {
    const active = sort.key === key;
    return (
      <th
        className={`sortable ${cls}`}
        aria-sort={active ? (sort.asc ? "ascending" : "descending") : "none"}
        onClick={() => setSort({ key, asc: active ? !sort.asc : key === "device_id" || key === "severity" || key === "soc" })}
      >
        {label} {active ? (sort.asc ? "▲" : "▼") : ""}
      </th>
    );
  };

  return (
    <section className="card">
      <header>
        <h2>Fleet</h2>
        <span className="muted small">{rows.length} of {devices.length} buses · click a row for history and health</span>
      </header>
      <div className="card-body toolbar">
        <input
          className="search"
          type="search"
          placeholder="Search bus, e.g. 017"
          value={query}
          onChange={(e) => onQuery(e.target.value)}
          aria-label="Search buses"
        />
        <div className="chips" role="group" aria-label="Filter">
          {CHIPS.map(([f, label]) => (
            <button key={f} className="chip" aria-pressed={filter === f} onClick={() => onFilter(f)}>
              {label}
            </button>
          ))}
        </div>
      </div>
      <div className="fleet-scroll">
        <table>
          <thead>
            <tr>
              {th("device_id", "Bus")}
              {th("severity", "Condition")}
              {th("temp", "Battery temp", "r")}
              {th("soc", "Charge", "r")}
              {th("last_seen", "Last seen", "r")}
              <th>Alert</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((d) => (
              <tr key={d.device_id} className="clickable" onClick={() => (window.location.hash = busHref(d.device_id))}>
                <td><a href={busHref(d.device_id)} onClick={(e) => e.stopPropagation()}><b>{d.device_id}</b></a></td>
                <td><ConditionBadge condition={d.condition} /></td>
                <td className="r num">{fmtTemp(d.battery.temp_c)}</td>
                <td className="r num">
                  {fmtPct(d.battery.soc)}
                  <span className="meter" aria-hidden><i style={{ width: `${d.battery.soc ?? 0}%` }} /></span>
                </td>
                <td className="r num">{fmtAgo(d.last_seen_ago_s)}</td>
                <td className="small">
                  {d.open_alert
                    ? `#${d.open_alert.alert_id} · ${fmtDuration(d.open_alert.duration_s)} · peak ${fmtTemp(d.open_alert.max_temp_c)}`
                    : <span className="muted">—</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {rows.length === 0 && <div className="empty">No buses match this filter.</div>}
      </div>
    </section>
  );
}
