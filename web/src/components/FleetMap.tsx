import { useEffect, useRef } from "react";
import { CircleMarker, MapContainer, TileLayer, Tooltip, useMap } from "react-leaflet";
import type { LatLngBoundsExpression } from "leaflet";
import type { Device } from "../api";
import { fmtAgo, fmtPct, fmtTemp } from "../format";
import { busHref } from "../router";
import { CONDITION_LABEL, Icon, conditionColor } from "./Status";

const BENGALURU: [number, number] = [12.9716, 77.5946];

/** Fits the map to the fleet once, on first data; afterwards the user controls the view. */
function FitOnce({ devices }: { devices: Device[] }) {
  const map = useMap();
  const done = useRef(false);
  useEffect(() => {
    const pts = devices.filter((d) => d.gps.lat != null).map((d) => [d.gps.lat!, d.gps.lon!] as [number, number]);
    if (done.current || pts.length === 0) return;
    map.fitBounds(pts as LatLngBoundsExpression, { padding: [30, 30], maxZoom: 14 });
    done.current = true;
  }, [devices, map]);
  return null;
}

interface Props {
  devices: Device[];
  highlighted: Set<string>;
}

export function FleetMap({ devices, highlighted }: Props) {
  // Draw problem buses last so they sit on top.
  const ordered = [...devices].reverse();
  return (
    <section className="card">
      <header>
        <h2>Live map</h2>
        <div className="map-legend right">
          {(["ok", "warm", "overheat", "offline"] as const).map((c) => (
            <span key={c}><Icon kind={c} size={12} /> {CONDITION_LABEL[c]}</span>
          ))}
        </div>
      </header>
      <MapContainer center={BENGALURU} zoom={12} className="map" scrollWheelZoom>
        <TileLayer
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
        />
        <FitOnce devices={devices} />
        {ordered.map((d) => {
          if (d.gps.lat == null || d.gps.lon == null) return null;
          const dim = !highlighted.has(d.device_id);
          const color = conditionColor(d.condition);
          const offline = d.condition === "offline";
          return (
            <CircleMarker
              key={d.device_id}
              center={[d.gps.lat, d.gps.lon]}
              // secondary encoding: problem buses are bigger, offline ones are hollow
              radius={d.condition === "overheat" ? 10 : d.condition === "ok" ? 6 : 8}
              pathOptions={{
                color: offline ? color : "#ffffff",
                weight: 2,
                fillColor: color,
                fillOpacity: dim ? 0.15 : offline ? 0.25 : 0.95,
                opacity: dim ? 0.3 : 1,
              }}
              eventHandlers={{ click: () => (window.location.hash = busHref(d.device_id)) }}
            >
              <Tooltip direction="top" offset={[0, -8]}>
                <b>{d.device_id}</b> · {CONDITION_LABEL[d.condition]}
                <br />
                {fmtTemp(d.battery.temp_c)} · charge {fmtPct(d.battery.soc)}
                <br />
                last seen {fmtAgo(d.last_seen_ago_s)}
              </Tooltip>
            </CircleMarker>
          );
        })}
      </MapContainer>
    </section>
  );
}
