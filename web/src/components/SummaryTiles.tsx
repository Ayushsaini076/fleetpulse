import type { Summary } from "../api";
import { Icon } from "./Status";

export type Filter = "all" | "online" | "overheat" | "offline" | "warm";

interface Props {
  summary: Summary | null;
  filter: Filter;
  onFilter: (f: Filter) => void;
}

export function SummaryTiles({ summary: s, filter, onFilter }: Props) {
  const v = (n: number | undefined) => (s ? n : "–");
  const toggle = (f: Filter) => onFilter(filter === f ? "all" : f);
  return (
    <div className="tiles">
      <button className="tile" aria-pressed={filter === "online"} onClick={() => toggle("online")}>
        <span className="label"><Icon kind="ok" /> Online</span>
        <span className="value num">
          {v(s?.online)} <small>/ {v(s?.total)}</small>
        </span>
        <span className="hint">sent data in the last {s ? s.offline_after_s / 60 : 5} min</span>
      </button>
      <button className="tile" aria-pressed={filter === "offline"} onClick={() => toggle("offline")}>
        <span className="label"><Icon kind="offline" /> Offline</span>
        <span className="value num">{v(s?.offline)}</span>
        <span className="hint">silent for over {s ? s.offline_after_s / 60 : 5} min</span>
      </button>
      <button className="tile" aria-pressed={filter === "overheat"} onClick={() => toggle("overheat")}>
        <span className="label"><Icon kind="overheat" /> Overheating</span>
        <span className="value num">{v(s?.overheating)}</span>
        <span className="hint">open alerts (above 55 °C)</span>
      </button>
      <button className="tile" aria-pressed={filter === "warm"} onClick={() => toggle("warm")}>
        <span className="label"><Icon kind="warm" /> Warm</span>
        <span className="value num">{v(s?.warm)}</span>
        <span className="hint">50 °C or more, no alert yet</span>
      </button>
      <a className="tile" href="/stats" target="_blank" rel="noreferrer" style={{ color: "inherit", textDecoration: "none" }}>
        <span className="label"><Icon kind="info" /> Rejected messages</span>
        <span className="value num">{v(s?.rejected_last_hour)}</span>
        <span className="hint">last hour · open /stats ↗</span>
      </a>
    </div>
  );
}
