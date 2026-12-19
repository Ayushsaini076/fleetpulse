"""Parsing and validation of device messages, plus device-clock sanity checks."""
import json
import math
import os
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

MAX_BODY_BYTES = 16 * 1024

# A device timestamp is trusted only inside this window around the server clock.
# The past window is wide on purpose: a bus that loses connectivity buffers its
# readings and flushes them later, and those late readings are legitimate.
CLOCK_MAX_PAST = timedelta(seconds=int(os.getenv("CLOCK_MAX_PAST_SECONDS", str(24 * 3600))))
CLOCK_MAX_FUTURE = timedelta(seconds=int(os.getenv("CLOCK_MAX_FUTURE_SECONDS", "300")))


@dataclass(frozen=True)
class Message:
    device_id: str
    seq: int
    ts: datetime
    soc: float
    temp_c: float
    lat: float
    lon: float


class Rejected(Exception):
    def __init__(self, reason: str, detail: str = "", device_id: Optional[str] = None):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail
        self.device_id = device_id


def _reject_constant(name: str):
    raise ValueError(f"non-finite number {name} is not valid JSON")


def _number(obj: dict, key: str, reason: str, device_id: str) -> float:
    value = obj.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise Rejected(reason, f"{key} must be a finite number, got {value!r}", device_id)
    return float(value)


def parse_ts(value) -> datetime:
    if not isinstance(value, str):
        raise ValueError("ts must be a string")
    ts = datetime.fromisoformat(value)
    if ts.tzinfo is None:
        raise ValueError("ts must include a timezone (e.g. trailing Z)")
    return ts


def parse_message(body: bytes) -> Message:
    if len(body) > MAX_BODY_BYTES:
        raise Rejected("too_large", f"{len(body)} bytes")
    try:
        data = json.loads(body, parse_constant=_reject_constant)
    except (ValueError, UnicodeDecodeError) as exc:
        raise Rejected("malformed_json", str(exc)[:200])
    if not isinstance(data, dict):
        raise Rejected("not_an_object", type(data).__name__)

    device_id = data.get("device_id")
    if not isinstance(device_id, str) or not device_id.strip() or len(device_id) > 64:
        raise Rejected("bad_device_id", repr(device_id)[:100])

    seq = data.get("seq")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 0:
        raise Rejected("bad_seq", repr(seq)[:100], device_id)

    try:
        ts = parse_ts(data.get("ts"))
    except (ValueError, TypeError) as exc:
        raise Rejected("bad_ts", str(exc)[:200], device_id)

    battery = data.get("battery")
    if battery is None:
        raise Rejected("missing_battery", "", device_id)
    if not isinstance(battery, dict):
        raise Rejected("bad_battery", "battery must be an object", device_id)
    soc = _number(battery, "soc", "bad_battery", device_id)
    temp_c = _number(battery, "temp_c", "bad_battery", device_id)
    if not 0 <= soc <= 100:
        raise Rejected("bad_battery", f"soc out of range: {soc}", device_id)

    gps = data.get("gps")
    if gps is None:
        raise Rejected("missing_gps", "", device_id)
    if not isinstance(gps, dict):
        raise Rejected("bad_gps", "gps must be an object", device_id)
    lat = _number(gps, "lat", "bad_gps", device_id)
    lon = _number(gps, "lon", "bad_gps", device_id)
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise Rejected("bad_gps", f"lat/lon out of range: {lat},{lon}", device_id)

    return Message(device_id, seq, ts, soc, temp_c, lat, lon)


def effective_ts(device_ts: datetime, received_at: datetime) -> tuple[datetime, bool]:
    """Return (ts to use, clock_suspect).

    A plausible device timestamp is used as-is (it is the real event time, and
    keeps buffered / out-of-order readings in the right place). An implausible
    one (1970, a day in the future) is replaced by the server receive time and
    flagged; the original is still stored in telemetry.device_ts.
    """
    if device_ts < received_at - CLOCK_MAX_PAST or device_ts > received_at + CLOCK_MAX_FUTURE:
        return received_at, True
    return device_ts, False
