import {
  CartesianGrid, Line, LineChart, ReferenceArea, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import type { Point } from "../api";
import { fmtDateTime, fmtHM, fmtTime } from "../format";
import { useColors } from "../theme";

export interface Threshold {
  y: number;
  label: string;
}
export interface Span {
  from: number;
  to: number;
  label: string;
}

interface Props {
  points: Point[];
  value: (p: Point) => number;
  start: number;
  end: number;
  yDomain: [number, number];
  yStep: number;
  emptyText?: string;
  unit: string;
  name: string;
  thresholds?: Threshold[];
  spans?: Span[];
  bucketed: boolean;
  stepMs: number;
}

/**
 * One measure over time: a single 2px line on its own axis (never dual-axis),
 * dashed reference lines for thresholds, shaded spans for alert periods, and a
 * crosshair tooltip.
 */
export function TimeChart({ points, value, start, end, yDomain, unit, name, thresholds = [], spans = [], bucketed, stepMs, yStep, emptyText }: Props) {
  const c = useColors();
  // Break the line where data is missing (bus offline) instead of drawing across the gap.
  const data: { t: number; v: number | null; p: Point | null }[] = [];
  points.forEach((p, i) => {
    if (i > 0 && p.t - points[i - 1].t > 3 * stepMs) data.push({ t: points[i - 1].t + stepMs, v: null, p: null });
    data.push({ t: p.t, v: value(p), p });
  });
  const tickFmt = end - start > 30 * 60_000 ? fmtHM : fmtTime;

  // Round y-axis ticks (30, 40, 50 ...), widened if the data goes beyond the default domain.
  const vals = data.map((d) => d.v).filter((v): v is number => v != null);
  const lo = Math.min(yDomain[0], Math.floor(Math.min(...vals, Infinity) / yStep) * yStep);
  const hi = Math.max(yDomain[1], Math.ceil(Math.max(...vals, -Infinity) / yStep) * yStep);
  const ticks = Array.from({ length: Math.round((hi - lo) / yStep) + 1 }, (_, i) => lo + i * yStep);

  if (points.length === 0) {
    return <div className="empty" style={{ height: 260, display: "grid", placeItems: "center" }}>{emptyText ?? "No readings in this time range."}</div>;
  }

  return (
    <ResponsiveContainer width="100%" height={260}>
      <LineChart data={data} margin={{ top: 12, right: 92, bottom: 0, left: 0 }}>
        <CartesianGrid stroke={c.grid} vertical={false} />
        <XAxis
          dataKey="t" type="number" scale="time" domain={[start, end]}
          tickFormatter={tickFmt} stroke={c["text-secondary"]} tick={{ fontSize: 11, fill: c["text-secondary"] }}
          tickLine={false} axisLine={{ stroke: c.grid }} minTickGap={40}
        />
        <YAxis
          domain={[lo, hi]} ticks={ticks} width={48}
          tick={{ fontSize: 11, fill: c["text-secondary"] }} tickLine={false} axisLine={false}
          tickFormatter={(v: number) => `${Math.round(v)}${unit === "%" ? "%" : "°"}`}
        />
        {spans.map((s, i) => (
          <ReferenceArea key={i} x1={Math.max(s.from, start)} x2={Math.min(s.to, end)} fill={c["critical-tint"]} fillOpacity={1}
            ifOverflow="hidden" label={(Math.min(s.to, end) - Math.max(s.from, start)) / (end - start) > 0.08
              ? { value: s.label, position: "insideTop", fontSize: 11, fill: c.text } : undefined} />
        ))}
        {thresholds.map((th) => (
          <ReferenceLine key={th.y} y={th.y} stroke={c["text-secondary"]} strokeWidth={1.5} strokeDasharray="6 4"
            label={{ value: th.label, position: "right", fontSize: 11, fill: c["text-secondary"] }} />
        ))}
        <Tooltip
          cursor={{ stroke: c["text-secondary"], strokeWidth: 1 }}
          isAnimationActive={false}
          content={({ active, payload }) => {
            if (!active || !payload?.length) return null;
            const d = payload[0].payload as { t: number; v: number | null; p: Point | null };
            if (d.v == null || !d.p) return null;
            return (
              <div className="tooltip">
                <div className="t">{fmtDateTime(d.t)}</div>
                <div className="v">{name}: {d.v.toFixed(1)} {unit}</div>
                {bucketed && d.p.readings > 1 && (
                  <div className="t">{d.p.readings} readings{unit === "°C" ? ` · avg ${d.p.temp.toFixed(1)} °C` : ""}</div>
                )}
                {d.p.clockSuspect && <div className="t">device clock was wrong; placed at receive time</div>}
              </div>
            );
          }}
        />
        <Line
          type="monotone" dataKey="v" stroke={c["series-1"]} strokeWidth={2} dot={false}
          activeDot={{ r: 4, stroke: c.surface, strokeWidth: 2 }} isAnimationActive={false} connectNulls={false}
        />
      </LineChart>
    </ResponsiveContainer>
  );
}
