import { useState } from "react";
import { CircleMarker, MapContainer, Polyline, TileLayer, Tooltip } from "react-leaflet";
import type { LatLngBoundsExpression } from "leaflet";
import { api } from "../api";
import { fmtAgo, fmtDateTime, fmtDuration, fmtPct, fmtTemp, fmtTime } from "../format";
import { useColors } from "../theme";
import { usePoll } from "../usePoll";
import { ConditionBadge, Icon, LevelLabel, conditionColor } from "./Status";
import { TimeChart } from "./TimeChart";

const RANGES = [
  { key: "15m", label: "15 min", ms: 15 * 60_000, every: undefined, stepMs: 1000, note: "every reading" },
  { key: "1h", label: "1 hour", ms: 3600_000, every: "10s", stepMs: 10_000, note: "peak per 10 s" },
  { key: "6h", label: "6 hours", ms: 6 * 3600_000, every: "1m", stepMs: 60_000, note: "peak per minute" },
  { key: "24h", label: "24 hours", ms: 24 * 3600_000, every: "5m", stepMs: 300_000, note: "peak per 5 min" },
] as const;
type RangeKey = (typeof RANGES)[number]["key"];

export function BusDetail({ id }: { id: string }) {
  const [rangeKey, setRangeKey] = useState<RangeKey>("15m");
  const [showTable, setShowTable] = useState(false);
  const range = RANGES.find((r) => r.key === rangeKey)!;
  const colors = useColors();

  const dev = usePoll(() => api.device(id), 3000, [id]);
  const hist = usePoll(() => api.history(id, range.key, range.every), range.every ? 15000 : 3000, [id, rangeKey]);
  const alerts = usePoll(() => api.alerts({ device_id: id, limit: 50 }), 5000, [id]);
  const [diagOpen, setDiagOpen] = useState(false);
  const diag = usePoll(() => (diagOpen ? api.diagnostics(id) : Promise.resolve(null)), 5000, [id, diagOpen]);

  if (dev.error && !dev.data) {
    return (
      <div className="banner">
        Could not load <b>{id}</b>: {dev.error}. <a href="#/">Back to fleet</a>
      </div>
    );
  }
  const d = dev.data;
  const points = hist.data ?? [];
  const end = hist.updatedAt ?? Date.now();
  const start = end - range.ms;
  const spans = (alerts.data ?? [])
    .filter((a) => Date.parse(a.opened_at) < end && (!a.closed_at || Date.parse(a.closed_at) > start))
    .map((a) => ({
      from: Date.parse(a.opened_at),
      to: a.closed_at ? Date.parse(a.closed_at) : end,
      label: `Alert #${a.alert_id}`,
    }));
  const emptyText = d?.status === "offline"
    ? `No readings in the last ${range.label}: this bus has been offline for ${fmtDuration(d.last_seen_ago_s)}. Pick a longer range to see its last data.`
    : undefined;
  const route = points.filter((p) => p.lat != null).map((p) => [p.lat, p.lon] as [number, number]);
  const bounds: LatLngBoundsExpression | undefined =
    route.length > 0 ? route : d?.gps.lat != null ? [[d.gps.lat, d.gps.lon!]] : undefined;

  return (
    <div>
      <a className="back" href="#/">← All buses</a>
      <div className="detail-head">
        <h2>{id}</h2>
        {d && <ConditionBadge condition={d.condition} />}
        {d && <span className="muted">last message {fmtAgo(d.last_seen_ago_s)} · {fmtDateTime(d.last_seen)}</span>}
        {dev.error && <span className="badge serious"><Icon kind="serious" /> refresh failed</span>}
      </div>

      {/* Health check: the README's triage steps, answered automatically */}
      <div className="findings" aria-live="polite">
        {d?.health.map((f, i) => (
          <div key={i} className={`finding ${f.level}`}>
            <Icon kind={f.level} size={18} />
            <div>
              <span className="title">{f.title}</span>
              <LevelLabel level={f.level} />
            </div>
            <div className="detail">{f.detail}</div>
          </div>
        ))}
      </div>

      <div className="stats">
        <div className="card stat">
          <div className="label">Battery temperature</div>
          <div className="value num">{fmtTemp(d?.battery.temp_c)}</div>
          <div className="hint">alert above 55 °C ×3, clears below 50 °C</div>
        </div>
        <div className="card stat">
          <div className="label">Charge</div>
          <div className="value num">{fmtPct(d?.battery.soc)}</div>
          <div className="hint">state of charge</div>
        </div>
        <div className="card stat">
          <div className="label">Position</div>
          <div className="value num" style={{ fontSize: 16, paddingTop: 6 }}>
            {d?.gps.lat != null ? `${d.gps.lat.toFixed(5)}, ${d.gps.lon!.toFixed(5)}` : "—"}
          </div>
          <div className="hint">
            {d?.gps.lat != null && (
              <a href={`https://www.openstreetmap.org/?mlat=${d.gps.lat}&mlon=${d.gps.lon}#map=16/${d.gps.lat}/${d.gps.lon}`} target="_blank" rel="noreferrer">
                open in OpenStreetMap ↗
              </a>
            )}
          </div>
        </div>
        <div className="card stat">
          <div className="label">Messages stored</div>
          <div className="value num">{d?.counters.stored.toLocaleString() ?? "—"}</div>
          <div className="hint">
            {d ? `${d.counters.duplicates} duplicates · ${d.counters.out_of_order} late · ${d.counters.clock_suspect} bad clock` : ""}
          </div>
        </div>
      </div>

      <div className="toolbar" style={{ marginBottom: 12 }}>
        <span className="muted">History</span>
        <div className="segmented" role="group" aria-label="Time range">
          {RANGES.map((r) => (
            <button key={r.key} aria-pressed={r.key === rangeKey} onClick={() => setRangeKey(r.key)}>
              {r.label}
            </button>
          ))}
        </div>
        <span className="muted small">
          {points.length} points ({range.note}) · {fmtTime(start)} – {fmtTime(end)}
        </span>
        {hist.error && <span className="badge serious"><Icon kind="serious" /> {hist.error}</span>}
      </div>

      <div className="charts">
        <section className="card">
          <header><h2>Battery temperature</h2><span className="muted small">{range.every ? "peak per bucket" : "each reading"}</span></header>
          <div className="chart-wrap">
            <TimeChart
              points={points} value={(p) => p.tempMax} start={start} end={end} unit="°C" name="Temperature"
              yDomain={[30, 60]} yStep={10} emptyText={emptyText}
              thresholds={[{ y: 55, label: "opens > 55" }, { y: 50, label: "closes < 50" }]}
              spans={spans} bucketed={!!range.every} stepMs={range.stepMs}
            />
          </div>
          <div className="chart-note">Shaded: alert open. Dashed lines: alert thresholds. Gaps: no data received.</div>
        </section>
        <section className="card">
          <header><h2>Charge (SOC)</h2><span className="muted small">{range.every ? "average per bucket" : "each reading"}</span></header>
          <div className="chart-wrap">
            <TimeChart
              points={points} value={(p) => p.soc} start={start} end={end} unit="%" name="Charge"
              yDomain={[0, 100]} yStep={25} emptyText={emptyText} bucketed={!!range.every} stepMs={range.stepMs}
            />
          </div>
          <div className="chart-note">Falling to near 0% just before a bus goes offline points to a flat battery.</div>
        </section>
      </div>

      <div className="charts">
        <section className="card">
          <header><h2>Route</h2><span className="muted small">{range.label}</span></header>
          {bounds ? (
            <MapContainer key={`${id}-${rangeKey}`} bounds={bounds} boundsOptions={{ padding: [30, 30], maxZoom: 15 }} className="route-map">
              <TileLayer
                attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
                url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
              />
              <Polyline positions={route} pathOptions={{ color: colors["series-1"], weight: 3, opacity: 0.85 }} />
              {d?.gps.lat != null && (
                <CircleMarker center={[d.gps.lat, d.gps.lon!]} radius={8}
                  pathOptions={{ color: "#ffffff", weight: 2, fillColor: conditionColor(d.condition), fillOpacity: 1 }}>
                  <Tooltip>Latest position</Tooltip>
                </CircleMarker>
              )}
            </MapContainer>
          ) : <div className="empty">No position data.</div>}
        </section>

        <section className="card">
          <header><h2>Alerts for this bus</h2><span className="muted small">latest 50</span></header>
          <div className="table-scroll">
            <table>
              <thead>
                <tr><th>#</th><th>Status</th><th>Opened</th><th className="r">Lasted</th><th className="r">Peak</th></tr>
              </thead>
              <tbody>
                {alerts.data?.map((a) => (
                  <tr key={a.alert_id}>
                    <td className="num">{a.alert_id}</td>
                    <td>
                      {a.status === "open"
                        ? <span className="badge critical"><Icon kind="overheat" /> Open</span>
                        : <span className="badge good"><Icon kind="ok" /> Closed</span>}
                    </td>
                    <td className="num">{fmtDateTime(a.opened_at)}</td>
                    <td className="r num">{fmtDuration(a.duration_s)}{a.status === "open" ? " so far" : ""}</td>
                    <td className="r num">{fmtTemp(a.max_temp_c)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {alerts.data?.length === 0 && <div className="empty">This bus has never overheated.</div>}
          </div>
        </section>
      </div>

      <div className="stack">
        <details className="card" onToggle={(e) => setShowTable((e.target as HTMLDetailsElement).open)}>
          <summary>Readings as a table ({points.length})</summary>
          {showTable && (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>Time</th><th className="r">Temp {range.every ? "(peak / avg)" : ""}</th>
                    <th className="r">Charge</th><th className="r">Lat, lon</th>{range.every && <th className="r">Readings</th>}
                  </tr>
                </thead>
                <tbody>
                  {[...points].reverse().slice(0, 1000).map((p) => (
                    <tr key={p.t}>
                      <td className="num">{fmtDateTime(p.t)}{p.clockSuspect ? " ⚠ clock" : ""}</td>
                      <td className="r num">{range.every ? `${p.tempMax.toFixed(1)} / ${p.temp.toFixed(1)}` : p.temp.toFixed(1)} °C</td>
                      <td className="r num">{p.soc.toFixed(1)}%</td>
                      <td className="r num">{p.lat.toFixed(5)}, {p.lon.toFixed(5)}</td>
                      {range.every && <td className="r num">{p.readings}</td>}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </details>

        <details className="card" onToggle={(e) => setDiagOpen((e.target as HTMLDetailsElement).open)}>
          <summary>Diagnostics: rejected messages and arrival order</summary>
          {diagOpen && (
            <div className="card-body stack">
              <div className="kv">
                <div><span className="muted small">Stored</span><b className="num">{d?.counters.stored ?? "—"}</b></div>
                <div><span className="muted small">Duplicates dropped</span><b className="num">{d?.counters.duplicates ?? "—"}</b></div>
                <div><span className="muted small">Arrived late (out of order)</span><b className="num">{d?.counters.out_of_order ?? "—"}</b></div>
                <div><span className="muted small">Wrong device clock</span><b className="num">{d?.counters.clock_suspect ?? "—"}</b></div>
              </div>
              <div>
                <b>Rejected messages</b>{" "}
                <span className="muted small">
                  {diag.data && Object.keys(diag.data.rejections_by_reason).length
                    ? Object.entries(diag.data.rejections_by_reason).map(([r, n]) => `${r}: ${n}`).join(" · ")
                    : "none"}
                </span>
                {diag.data && diag.data.recent_rejections.length > 0 && (
                  <table>
                    <thead><tr><th>Received</th><th>Reason</th><th>Raw body (truncated)</th></tr></thead>
                    <tbody>
                      {diag.data.recent_rejections.map((r, i) => (
                        <tr key={i}>
                          <td className="num" style={{ whiteSpace: "nowrap" }}>{fmtDateTime(r.received_at)}</td>
                          <td>{r.reason}</td>
                          <td><pre className="raw">{r.raw_body}</pre></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
              <div>
                <b>Last messages, in arrival order</b>{" "}
                <span className="muted small">compare the device's clock with ours</span>
                <table>
                  <thead><tr><th className="r">seq</th><th>Received (server)</th><th>Device timestamp</th><th>Stored at</th><th className="r">Temp</th></tr></thead>
                  <tbody>
                    {diag.data?.recent_messages_by_arrival.map((m) => (
                      <tr key={m.seq}>
                        <td className="r num">{m.seq}</td>
                        <td className="num">{fmtDateTime(m.received_at)}</td>
                        <td className="num">{m.device_ts}{m.clock_suspect ? " ⚠ implausible" : ""}</td>
                        <td className="num">{fmtDateTime(m.ts)}</td>
                        <td className="r num">{fmtTemp(m.temp_c)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="small">
                Raw JSON: <a href={`/devices/${encodeURIComponent(id)}`} target="_blank" rel="noreferrer">state</a> ·{" "}
                <a href={`/devices/${encodeURIComponent(id)}/diagnostics`} target="_blank" rel="noreferrer">diagnostics</a> ·{" "}
                <a href={`/devices/${encodeURIComponent(id)}/telemetry?last=15m`} target="_blank" rel="noreferrer">telemetry</a>
              </div>
            </div>
          )}
        </details>
      </div>
    </div>
  );
}
