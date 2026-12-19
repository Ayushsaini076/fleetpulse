"""Plain-English health check for one bus.

Turns the triage steps from the README into findings an operator can read.
Pure function: all inputs are passed in, so it is unit-tested without a database.
"""
from dataclasses import dataclass, field
from typing import Literal, Optional

Level = Literal["critical", "serious", "warning", "info", "good"]

LOW_SOC = 10.0
CLOCK_LAG_S = 120


@dataclass
class HealthInputs:
    offline: bool
    seconds_since_last_seen: float
    soc: Optional[float]
    temp_c: Optional[float]
    lat: Optional[float]
    lon: Optional[float]
    open_alert_minutes: Optional[float] = None
    open_alert_max_temp: Optional[float] = None
    stored_10m: int = 0
    rejected_10m: dict[str, int] = field(default_factory=dict)
    clock_suspect_10m: int = 0
    latest_lag_s: float = 0.0              # last_seen - latest_ts (server time vs newest reading)
    duplicates_total: int = 0
    duplicate_recent: bool = False         # a duplicate arrived in the last 10 min
    other_offline: int = 0                 # other buses offline right now


def ago(seconds: float) -> str:
    seconds = max(0, int(seconds))
    if seconds < 90:
        return f"{seconds} s"
    if seconds < 90 * 60:
        return f"{round(seconds / 60)} min"
    if seconds < 48 * 3600:
        return f"{seconds / 3600:.1f} h"
    return f"{seconds / 86400:.1f} days"


def _reasons(rejected: dict[str, int]) -> str:
    return ", ".join(f"{r} ({n})" for r, n in sorted(rejected.items(), key=lambda x: -x[1]))


def assess(h: HealthInputs) -> list[dict]:
    out: list[dict] = []

    def add(level: Level, title: str, detail: str) -> None:
        out.append({"level": level, "title": title, "detail": detail})

    rejected = sum(h.rejected_10m.values())

    if h.open_alert_minutes is not None:
        now = f" Now {h.temp_c:.1f} °C." if h.temp_c is not None else ""
        add("critical", "Battery overheating",
            f"Above 55 °C for {ago(h.open_alert_minutes * 60)}, peak {h.open_alert_max_temp:.1f} °C.{now} "
            "The alert closes when it drops below 50 °C.")

    if h.offline:
        detail = f"No valid message for {ago(h.seconds_since_last_seen)}."
        if rejected:
            detail += (f" Messages are still arriving but all are rejected: {_reasons(h.rejected_10m)} "
                       "in the last 10 min. Likely a firmware or message-format change on the device.")
        elif h.soc is not None and h.soc < LOW_SOC:
            detail += f" Its battery was at {h.soc:.0f}% — it probably ran flat or was switched off."
        else:
            where = f" at its last position ({h.lat:.4f}, {h.lon:.4f})" if h.lat is not None else ""
            detail += (" Nothing is arriving at all: check the bus's power, modem / SIM and network "
                       f"coverage{where}.")
        if h.other_offline >= 3:
            detail += (f" {h.other_offline} other buses are offline too, so suspect the network or "
                       "this service before the bus.")
        add("serious", f"Offline for {ago(h.seconds_since_last_seen)}", detail)
    else:
        if rejected:
            pct = 100 * rejected / (rejected + h.stored_10m)
            add("serious" if pct >= 50 else "warning",
                f"{pct:.0f}% of messages rejected (last 10 min)",
                f"Reasons: {_reasons(h.rejected_10m)}. Rejected messages are not stored; the raw bodies "
                "are under Diagnostics.")
        if h.duplicate_recent and h.stored_10m == 0:
            add("serious", "Every message looks like a duplicate",
                "The bus is sending, but each message reuses a seq number we already stored. "
                "The device probably reset its counter after a reboot.")
        if h.latest_lag_s > CLOCK_LAG_S:
            add("serious", "Readings not updating",
                f"Messages arrive, but their timestamps are {ago(h.latest_lag_s)} older than the newest "
                "stored reading, so they don't count as \"latest\". The device clock probably jumped backwards.")

    if h.clock_suspect_10m:
        add("warning", "Device clock is wrong",
            f"{h.clock_suspect_10m} readings in the last 10 min had impossible timestamps (e.g. 1970 or "
            "in the future). They are kept and placed at the time we received them. Fix the device's "
            "time sync (NTP / GPS time).")

    if h.duplicate_recent and h.stored_10m > 0:
        add("info", "Some messages arrive twice",
            f"{h.duplicates_total} duplicates dropped so far; each reading is stored once. Usually network "
            "retries — no action needed.")

    if not out:
        add("good", "Healthy", f"Reporting normally; last message {ago(h.seconds_since_last_seen)} ago.")
    return out
