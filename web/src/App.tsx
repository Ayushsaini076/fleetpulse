import { useMemo, useState } from "react";
import { api } from "./api";
import { AlertsPanel } from "./components/AlertsPanel";
import { BusDetail } from "./components/BusDetail";
import { FleetMap } from "./components/FleetMap";
import { FleetTable, matchesFilter } from "./components/FleetTable";
import { SummaryTiles, type Filter } from "./components/SummaryTiles";
import { useRoute } from "./router";
import { useNow, usePoll } from "./usePoll";

function Fleet() {
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");
  const summary = usePoll(api.summary, 2000);
  const devices = usePoll(api.devices, 2000);
  const open = usePoll(() => api.alerts({ status: "open" }), 3000);
  const closed = usePoll(() => api.alerts({ status: "closed", limit: 15 }), 5000);

  const list = devices.data ?? [];
  const highlighted = useMemo(() => {
    const q = query.trim().toLowerCase();
    return new Set(list.filter((d) => matchesFilter(d, filter) && (!q || d.device_id.toLowerCase().includes(q))).map((d) => d.device_id));
  }, [list, filter, query]);

  return (
    <>
      <SummaryTiles summary={summary.data} filter={filter} onFilter={setFilter} />
      <div className="grid-main">
        <FleetMap devices={list} highlighted={highlighted} />
        <AlertsPanel open={open.data} closed={closed.data} />
      </div>
      <FleetTable devices={list} filter={filter} onFilter={setFilter} query={query} onQuery={setQuery} />
    </>
  );
}

/** Small "live" indicator: goes red when the API stops answering. */
function LiveIndicator() {
  const health = usePoll(() => fetch("/healthz").then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`)))), 3000);
  const now = useNow();
  const stale = !!health.error || (health.updatedAt != null && now - health.updatedAt > 10_000);
  return (
    <span className="live small muted" role="status">
      <span className={`pulse ${stale ? "stale" : ""}`} />
      {stale ? `API not responding${health.error ? `: ${health.error}` : ""}` : "Live · refreshes every 2 s"}
    </span>
  );
}

export default function App() {
  const route = useRoute();
  return (
    <div className="app">
      <div className="topbar">
        <h1><a href="#/">FleetPulse</a></h1>
        <span className="muted small">electric-bus fleet</span>
        <LiveIndicator />
      </div>
      {route.page === "bus" ? <BusDetail key={route.id} id={route.id} /> : <Fleet />}
    </div>
  );
}
