import type { Alert } from "../api";
import { fmtAgo, fmtDuration, fmtTemp, secondsSince } from "../format";
import { busHref } from "../router";
import { Icon } from "./Status";

interface Props {
  open: Alert[] | null;
  closed: Alert[] | null;
}

export function AlertsPanel({ open, closed }: Props) {
  return (
    <section className="card" style={{ display: "flex", flexDirection: "column", minHeight: 0 }}>
      <header>
        <h2>Overheat alerts</h2>
        <a className="right small" href="/alerts" target="_blank" rel="noreferrer">JSON ↗</a>
      </header>
      <div style={{ overflowY: "auto", maxHeight: 440 }}>
        <div className="section-label">Open now · {open?.length ?? "–"}</div>
        {open && open.length === 0 && <div className="empty" style={{ padding: 12 }}>No battery is overheating.</div>}
        <ul className="alert-list">
          {open?.map((a) => (
            <li key={a.alert_id}>
              <span>
                <Icon kind="overheat" /> <a className="bus" href={busHref(a.device_id)}>{a.device_id}</a>
              </span>
              <span className="num">{fmtTemp(a.current_temp_c)} now</span>
              <span className="muted small">overheating for {fmtDuration(a.duration_s)}</span>
              <span className="muted small num">peak {fmtTemp(a.max_temp_c)}</span>
            </li>
          ))}
        </ul>
        <div className="section-label">Recently closed</div>
        {closed && closed.length === 0 && <div className="empty" style={{ padding: 12 }}>None yet.</div>}
        <ul className="alert-list">
          {closed?.map((a) => (
            <li key={a.alert_id}>
              <span>
                <Icon kind="ok" /> <a className="bus" href={busHref(a.device_id)}>{a.device_id}</a>
              </span>
              <span className="muted small">{fmtAgo(secondsSince(a.closed_at))}</span>
              <span className="muted small">lasted {fmtDuration(a.duration_s)}</span>
              <span className="muted small num">peak {fmtTemp(a.max_temp_c)}</span>
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}
