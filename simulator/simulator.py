"""Pretends to be NUM_BUSES buses, each POSTing one telemetry message per second.

Most buses behave normally. A few are given a "role" so that every edge case
the backend must handle is produced continuously:

  bus-003  overheat_cycle    every 60 s plays 54,56,57,58 (opens at 58), 56,52,53 (stays open), 49 (closes)
  bus-004  glitch            one isolated 63 C reading every 45 s -> must NOT open an alert
  bus-005  duplicates        every 10th message is sent twice (same device_id + seq)
  bus-006  out_of_order      every 15 s one message is held back and sent after the next one
  bus-007  clock_1970        every 20th message has a ts in 1970
  bus-008  clock_future      every 20th message has a ts one day in the future
  bus-009  malformed         every 20th message is truncated JSON, every 20th (offset) has no battery
  bus-010  sustained_overheat  hot for ~3 minutes, dipping to 52-53 now and then -> exactly ONE alert
  bus-017  goes_silent       stops sending after SILENT_AFTER_SECONDS -> offline 5 minutes later
"""
import asyncio
import json
import logging
import math
import os
import random
import time
from collections import Counter
from datetime import datetime, timedelta, timezone

import httpx

INGEST_URL = os.getenv("INGEST_URL", "http://localhost:8000/ingest")
NUM_BUSES = int(os.getenv("NUM_BUSES", "20"))
SILENT_BUS = os.getenv("SILENT_BUS", "bus-017")
SILENT_AFTER_S = float(os.getenv("SILENT_AFTER_SECONDS", "120"))
REPORT_EVERY_S = 30

ROLES = {
    "bus-003": "overheat_cycle",
    "bus-004": "glitch",
    "bus-005": "duplicates",
    "bus-006": "out_of_order",
    "bus-007": "clock_1970",
    "bus-008": "clock_future",
    "bus-009": "malformed",
    "bus-010": "sustained_overheat",
    SILENT_BUS: "goes_silent",
}

OVERHEAT_SCRIPT = [54, 56, 57, 58, 56, 52, 53, 49]

logging.basicConfig(level=logging.INFO, format="%(asctime)s simulator %(message)s")
log = logging.getLogger()
logging.getLogger("httpx").setLevel(logging.WARNING)
results: Counter = Counter()
# Per report window: request latencies (s) and how late each bus woke vs its 1 s schedule.
latencies: list[float] = []
max_lag = 0.0


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


class Bus:
    def __init__(self, device_id: str, role: str):
        self.device_id = device_id
        self.role = role
        # Real devices persist seq across reboots. Seeding it from the clock (10/s,
        # faster than we send) keeps it increasing across simulator restarts.
        self.seq = int(time.time() * 10)
        self.tick = 0
        self.soc = random.uniform(50, 95)
        self.temp = random.uniform(34, 42)
        # Somewhere around Bengaluru, driving in a slow loop; a bigger fleet covers more of the city.
        spread = 0.05 if NUM_BUSES <= 20 else 0.12
        self.center = (12.9716 + random.uniform(-spread, spread), 77.5946 + random.uniform(-spread, spread))
        self.phase = random.uniform(0, 2 * math.pi)
        self.held: bytes | None = None

    # ---------------------------------------------------------------- readings
    def _temperature(self) -> float:
        # Normal: slow random walk between 30 and 45 C.
        self.temp = min(45.0, max(30.0, self.temp + random.uniform(-0.3, 0.3)))
        t = self.tick
        if self.role == "overheat_cycle":
            i = t % 60 - 20
            if 0 <= i < len(OVERHEAT_SCRIPT):
                return float(OVERHEAT_SCRIPT[i])
        elif self.role == "glitch" and t % 45 == 30:
            return 63.0
        elif self.role == "sustained_overheat":
            i = t % 600  # 10 minute cycle: hot from 30 s to 210 s
            if 30 <= i < 210:
                return 52.5 if i % 25 == 0 else round(random.uniform(56.0, 60.0), 1)
            if i == 210:
                return 48.0
        return round(self.temp, 1)

    def _message(self) -> dict:
        self.seq += 1
        self.soc = max(5.0, self.soc - random.uniform(0.0, 0.01))
        angle = self.phase + self.tick / 300
        return {
            "device_id": self.device_id,
            "seq": self.seq,
            "ts": iso(datetime.now(timezone.utc)),
            "battery": {"soc": round(self.soc, 1), "temp_c": self._temperature()},
            "gps": {"lat": round(self.center[0] + 0.01 * math.sin(angle), 6),
                    "lon": round(self.center[1] + 0.01 * math.cos(angle), 6)},
        }

    def next_payloads(self) -> list[tuple[str, bytes]]:
        """The (label, body) pairs to send this second."""
        msg = self._message()
        t = self.tick
        label = "normal"

        if self.role == "clock_1970" and t % 20 == 10:
            msg["ts"] = iso(datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=t))
            label = "clock_1970"
        elif self.role == "clock_future" and t % 20 == 10:
            msg["ts"] = iso(datetime.now(timezone.utc) + timedelta(days=1))
            label = "clock_future"
        elif self.role == "malformed" and t % 20 == 13:
            msg.pop("battery")
            label = "missing_battery"

        body = json.dumps(msg).encode()

        if self.role == "malformed" and t % 20 == 3:
            return [("malformed_json", body[:-9])]
        if self.role == "duplicates" and t % 10 == 5:
            return [("duplicate_first", body), ("duplicate_resend", body)]
        if self.role == "out_of_order":
            if t % 15 == 7:
                self.held = body          # delay this one...
                return []
            if t % 15 == 8 and self.held:
                held, self.held = self.held, None
                return [("in_order", body), ("out_of_order_late", held)]  # ...send it after its successor
        return [(label, body)]

    # ---------------------------------------------------------------- loop
    async def run(self, client: httpx.AsyncClient) -> None:
        loop = asyncio.get_running_loop()
        start = loop.time() + random.random()   # stagger the fleet
        while True:
            await asyncio.sleep(max(0.0, start + self.tick - loop.time()))
            global max_lag
            max_lag = max(max_lag, loop.time() - (start + self.tick))
            if self.role == "goes_silent" and self.tick >= SILENT_AFTER_S:
                log.info("%s goes silent now (seq=%s); expect it offline in 5 minutes",
                         self.device_id, self.seq)
                return
            for label, body in self.next_payloads():
                await send(client, label, body)
            self.tick += 1


async def send(client: httpx.AsyncClient, label: str, body: bytes) -> None:
    t0 = time.perf_counter()
    try:
        r = await client.post(INGEST_URL, content=body, headers={"content-type": "application/json"})
        latencies.append(time.perf_counter() - t0)
        outcome = str(r.status_code)
        if r.status_code == 200:
            outcome = r.json().get("result", outcome)
        results[(label, outcome)] += 1
    except httpx.HTTPError as exc:
        # A real device would buffer and retry; the simulator just counts it.
        results[(label, f"error:{type(exc).__name__}")] += 1


async def report() -> None:
    global max_lag
    while True:
        await asyncio.sleep(REPORT_EVERY_S)
        lat = sorted(latencies)
        latencies.clear()
        lag, max_lag = max_lag, 0.0
        if lat:
            pct = lambda q: lat[min(len(lat) - 1, int(q * len(lat)))] * 1000
            log.info("last %ss: %d requests (%.0f/s), latency p50 %.0f ms, p95 %.0f ms, p99 %.0f ms, "
                     "max %.0f ms; worst schedule lag %.0f ms%s",
                     REPORT_EVERY_S, len(lat), len(lat) / REPORT_EVERY_S, pct(0.5), pct(0.95), pct(0.99),
                     lat[-1] * 1000, lag * 1000, "  <-- FALLING BEHIND" if lag > 1.0 else "")
        summary = ", ".join(f"{label}->{outcome}: {n}" for (label, outcome), n in sorted(results.items()))
        log.info("totals: %s", summary)


async def main() -> None:
    buses = [Bus(f"bus-{i:03d}", ROLES.get(f"bus-{i:03d}", "normal")) for i in range(1, NUM_BUSES + 1)]
    for b in buses:
        if b.role != "normal":
            log.info("%s role=%s", b.device_id, b.role)
    log.info("simulating %d buses -> %s", len(buses), INGEST_URL)
    async with httpx.AsyncClient(timeout=5.0, limits=httpx.Limits(max_connections=50)) as client:
        await asyncio.gather(report(), *(b.run(client) for b in buses))


if __name__ == "__main__":
    asyncio.run(main())
