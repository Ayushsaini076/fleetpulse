import type { Condition, Level } from "../api";

/* Status is never colour alone: every badge pairs a colour with an icon shape and a word. */

type Kind = Condition | Level;

const COLOR: Record<Kind, string> = {
  overheat: "var(--critical)",
  critical: "var(--critical)",
  serious: "var(--serious)",
  warm: "var(--warning)",
  warning: "var(--warning)",
  offline: "var(--offline)",
  info: "var(--offline)",
  ok: "var(--good)",
  good: "var(--good)",
};

export const CONDITION_LABEL: Record<Condition, string> = {
  overheat: "Overheating",
  offline: "Offline",
  warm: "Warm",
  ok: "OK",
};

const LEVEL_LABEL: Record<Level, string> = {
  critical: "Critical",
  serious: "Serious",
  warning: "Warning",
  info: "Info",
  good: "Good",
};

export const conditionColor = (c: Condition) => COLOR[c];

export function Icon({ kind, size = 14 }: { kind: Kind; size?: number }) {
  const c = COLOR[kind];
  const common = { width: size, height: size, viewBox: "0 0 16 16", className: "icon", "aria-hidden": true };
  switch (kind) {
    case "overheat":
    case "critical": // flame-ish triangle with bang
      return (
        <svg {...common}>
          <path d="M8 1.5 15 14H1z" fill={c} />
          <path d="M8 6v4" stroke="#fff" strokeWidth="1.8" strokeLinecap="round" />
          <circle cx="8" cy="12" r="1" fill="#fff" />
        </svg>
      );
    case "serious":
      return (
        <svg {...common}>
          <rect x="2" y="2" width="12" height="12" rx="2" transform="rotate(45 8 8)" fill={c} />
          <path d="M8 5v3.5" stroke="#fff" strokeWidth="1.8" strokeLinecap="round" />
          <circle cx="8" cy="11" r="1" fill="#fff" />
        </svg>
      );
    case "warm":
    case "warning":
      return (
        <svg {...common}>
          <circle cx="8" cy="8" r="7" fill={c} />
          <path d="M8 4.5v4" stroke="#191919" strokeWidth="1.8" strokeLinecap="round" />
          <circle cx="8" cy="11.2" r="1" fill="#191919" />
        </svg>
      );
    case "offline":
      return (
        <svg {...common}>
          <circle cx="8" cy="8" r="6" fill="none" stroke={c} strokeWidth="2" />
          <path d="M4 12 12 4" stroke={c} strokeWidth="2" strokeLinecap="round" />
        </svg>
      );
    case "info":
      return (
        <svg {...common}>
          <circle cx="8" cy="8" r="7" fill={c} />
          <path d="M8 7.2v4.3" stroke="#fff" strokeWidth="1.8" strokeLinecap="round" />
          <circle cx="8" cy="4.8" r="1" fill="#fff" />
        </svg>
      );
    default: // ok / good
      return (
        <svg {...common}>
          <circle cx="8" cy="8" r="7" fill={c} />
          <path d="m4.8 8.2 2.2 2.2 4.2-4.6" fill="none" stroke="#fff" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      );
  }
}

export function ConditionBadge({ condition }: { condition: Condition }) {
  return (
    <span className={`badge ${condition}`}>
      <Icon kind={condition} />
      {CONDITION_LABEL[condition]}
    </span>
  );
}

export function LevelLabel({ level }: { level: Level }) {
  return <span className="lvl">{LEVEL_LABEL[level]}</span>;
}
