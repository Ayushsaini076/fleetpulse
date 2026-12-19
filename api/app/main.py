import asyncio
import json
import logging
import os
import re
from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal, Optional

import asyncpg
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import store
from .alerts import CLOSE_BELOW_C
from .health import HealthInputs, assess
from .validation import Rejected, parse_message, parse_ts

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("api")

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://fleet:fleet@localhost:5432/fleet")
OFFLINE_AFTER_S = int(os.getenv("OFFLINE_AFTER_SECONDS", "300"))
MAX_HISTORY_WINDOW = timedelta(days=int(os.getenv("MAX_HISTORY_DAYS", "7")))
MAX_HISTORY_ROWS = 100_000
WEB_DIR = Path(os.getenv("WEB_DIR", Path(__file__).resolve().parent.parent / "web"))

# In-process counters. They survive a database outage (the DB-backed counts
# don't), and reset when the process restarts.
process_counters: Counter = Counter()


@asynccontextmanager
async def lifespan(app: FastAPI):
    for attempt in range(30):
        try:
            app.state.pool = await asyncpg.create_pool(DATABASE_URL, min_size=2, max_size=20)
            break
        except (OSError, asyncpg.PostgresError) as exc:
            log.info("waiting for database (%s): %s", attempt, exc)
            await asyncio.sleep(1)
    else:
        raise RuntimeError("database not reachable")
    await store.init_schema(app.state.pool)
    log.info("ready; offline after %ss; dashboard %s", OFFLINE_AFTER_S,
             "enabled" if (WEB_DIR / "index.html").exists() else "not built")
    yield
    await app.state.pool.close()


app = FastAPI(title="FleetPulse", lifespan=lifespan)


def iso(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def r1(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(x, 1)


# --------------------------------------------------------------------------- time parameters

_DURATION = re.compile(r"^(\d+)\s*(s|m|h|d)$")
_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def parse_duration(value: str, name: str) -> timedelta:
    m = _DURATION.match(value.strip())
    if not m or int(m.group(1)) == 0:
        raise HTTPException(400, f"'{name}' must look like 30s, 15m, 1h or 7d")
    return timedelta(seconds=int(m.group(1)) * _UNITS[m.group(2)])


def parse_query_time(value: Optional[str], name: str, now: datetime) -> Optional[datetime]:
    """Accepts ISO-8601 with timezone, 'now', or a relative time such as -30m / -1h."""
    if value is None:
        return None
    v = value.strip()
    if v == "now":
        return now
    if v.startswith("-"):
        return now - parse_duration(v[1:], name)
    try:
        return parse_ts(v)
    except ValueError as exc:
        raise HTTPException(400, f"'{name}' must be an ISO-8601 time with timezone "
                                 f"(2026-12-18T09:00:00Z), 'now' or relative like -1h ({exc})")


# --------------------------------------------------------------------------- ingest

@app.post("/ingest")
async def ingest(request: Request):
    received_at = datetime.now(timezone.utc)
    body = await request.body()
    pool = request.app.state.pool
    try:
        msg = parse_message(body)
    except Rejected as rej:
        process_counters[f"rejected.{rej.reason}"] += 1
        log.info("rejected reason=%s device=%s detail=%s", rej.reason, rej.device_id, rej.detail)
        try:
            await store.record_rejection(pool, rej.reason, rej.detail, rej.device_id, body)
        except Exception:  # never let bookkeeping take the service down
            log.exception("could not record rejection")
        return JSONResponse(status_code=400, content={"error": rej.reason, "detail": rej.detail})

    try:
        result = await store.ingest(pool, msg, received_at)
    except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError) as exc:
        # The device should retry; dedupe on (device_id, seq) makes retries safe.
        process_counters["error.storage"] += 1
        log.error("storage error device=%s seq=%s: %s", msg.device_id, msg.seq, exc)
        return JSONResponse(status_code=503, content={"error": "storage_unavailable"})

    process_counters[f"accepted.{result['result']}"] += 1
    if result.get("clock_suspect"):
        process_counters["accepted.clock_suspect"] += 1
    return result


# --------------------------------------------------------------------------- 1. every bus now

Condition = Literal["overheat", "offline", "warm", "ok"]
SEVERITY = {"overheat": 0, "offline": 1, "warm": 2, "ok": 3}


def device_json(r) -> dict:
    if r["alert_id"] is not None:
        condition = "overheat"
    elif r["offline"]:
        condition = "offline"
    elif r["temp_c"] is not None and r["temp_c"] >= CLOSE_BELOW_C:
        condition = "warm"
    else:
        condition = "ok"
    return {
        # the fields from the brief
        "device_id": r["device_id"],
        "last_seen": iso(r["last_seen"]),
        "status": "offline" if r["offline"] else "online",
        "battery": {"soc": r["soc"], "temp_c": r["temp_c"]},
        "gps": {"lat": r["lat"], "lon": r["lon"]},
        # additions for easier reading
        "last_seen_ago_s": r1(r["ago_s"]),
        "latest_ts": iso(r["latest_ts"]),
        "condition": condition,
        "open_alert": None if r["alert_id"] is None else {
            "alert_id": r["alert_id"],
            "opened_at": iso(r["opened_at"]),
            "max_temp_c": r["max_temp_c"],
            "duration_s": r1(r["alert_age_s"]),
        },
    }


@app.get("/devices")
async def devices(request: Request,
                  status: Optional[Literal["online", "offline"]] = None,
                  condition: Optional[Condition] = None,
                  q: Optional[str] = Query(None, description="substring of device_id"),
                  sort: Literal["id", "severity", "temp", "soc", "last_seen"] = "id"):
    rows = [device_json(r) for r in await store.list_devices(request.app.state.pool, OFFLINE_AFTER_S)]
    if status:
        rows = [d for d in rows if d["status"] == status]
    if condition:
        rows = [d for d in rows if d["condition"] == condition]
    if q:
        rows = [d for d in rows if q.lower() in d["device_id"].lower()]
    if sort == "severity":
        rows.sort(key=lambda d: (SEVERITY[d["condition"]], -(d["battery"]["temp_c"] or 0)))
    elif sort == "temp":
        rows.sort(key=lambda d: -(d["battery"]["temp_c"] or 0))
    elif sort == "soc":
        rows.sort(key=lambda d: d["battery"]["soc"] or 0)
    elif sort == "last_seen":
        rows.sort(key=lambda d: -(d["last_seen_ago_s"] or 0))
    return rows


@app.get("/summary")
async def summary(request: Request):
    s = await store.summary(request.app.state.pool, OFFLINE_AFTER_S)
    return {
        "total": s["total"],
        "online": s["total"] - s["offline"],
        "offline": s["offline"],
        "overheating": s["open_alerts"],
        "warm": s["warm"],
        "rejected_last_hour": s["rejected_1h"],
        "offline_after_s": OFFLINE_AFTER_S,
        "server_now": iso(datetime.now(timezone.utc)),
    }


@app.get("/devices/{device_id}")
async def device(request: Request, device_id: str):
    """One bus: current state plus a plain-English health check."""
    pool = request.app.state.pool
    r = await store.get_device(pool, device_id, OFFLINE_AFTER_S)
    if r is None:
        raise HTTPException(404, f"unknown device {device_id}")
    d = device_json(r)
    h = await store.health_inputs(pool, device_id, OFFLINE_AFTER_S)
    d["health"] = assess(HealthInputs(
        offline=r["offline"], seconds_since_last_seen=r["ago_s"],
        soc=r["soc"], temp_c=r["temp_c"], lat=r["lat"], lon=r["lon"],
        open_alert_minutes=None if r["alert_id"] is None else r["alert_age_s"] / 60,
        open_alert_max_temp=r["max_temp_c"],
        stored_10m=h["stored_10m"], rejected_10m=json.loads(h["rejected_10m"]),
        clock_suspect_10m=h["clock_suspect_10m"], latest_lag_s=h["latest_lag_s"] or 0.0,
        duplicates_total=h["duplicate_count"], duplicate_recent=h["duplicate_recent"],
        other_offline=h["other_offline"]))
    d["counters"] = {"stored": h["msg_count"], "duplicates": h["duplicate_count"],
                     "out_of_order": h["out_of_order_count"], "clock_suspect": h["clock_suspect_count"]}
    d["first_seen"] = iso(h["first_seen"])
    return d


# --------------------------------------------------------------------------- 2. one bus's history

@app.get("/devices/{device_id}/telemetry")
async def device_telemetry(request: Request, device_id: str,
                           from_: Optional[str] = Query(None, alias="from"),
                           to: Optional[str] = Query(None),
                           last: Optional[str] = Query(None, description="shortcut: 15m, 1h, 24h"),
                           every: Optional[str] = Query(None, description="bucket size: 10s, 1m, 5m"),
                           limit: int = Query(10_000, ge=1, le=MAX_HISTORY_ROWS)):
    """Readings with from <= ts < to, ordered by ts. Defaults to the last hour.

    `from`/`to` take ISO-8601, `now`, or relative times (`-30m`). `last=1h` is the
    same as `from=-1h&to=now`. With `every`, readings are averaged per bucket
    (`temp_c` is the average, `temp_c_max` the peak) so long ranges stay small.
    """
    pool = request.app.state.pool
    now = datetime.now(timezone.utc)
    if last:
        if from_ or to:
            raise HTTPException(400, "use either 'last' or 'from'/'to', not both")
        end, start = now, now - parse_duration(last, "last")
    else:
        end = parse_query_time(to, "to", now) or now
        start = parse_query_time(from_, "from", now) or end - timedelta(hours=1)
    if start >= end:
        raise HTTPException(400, "'from' must be earlier than 'to'")
    if end - start > MAX_HISTORY_WINDOW:
        raise HTTPException(400, f"time range too large (max {MAX_HISTORY_WINDOW.days} days)")
    if not await store.device_exists(pool, device_id):
        raise HTTPException(404, f"unknown device {device_id}")

    if every:
        bucket = parse_duration(every, "every")
        rows = await store.telemetry_bucketed(pool, device_id, start, end, bucket, limit)
        return [
            {
                "device_id": device_id,
                "ts": iso(r["bucket"]),
                "readings": r["n"],
                "battery": {"soc": r1(r["soc_avg"]), "temp_c": r1(r["temp_avg"]),
                            "temp_c_max": r1(r["temp_max"])},
                "gps": {"lat": r["lat"], "lon": r["lon"]},
            }
            for r in rows
        ]

    rows = await store.telemetry(pool, device_id, start, end, limit)
    return [
        {
            "device_id": device_id,
            "seq": r["seq"],
            "ts": iso(r["ts"]),
            "received_at": iso(r["received_at"]),
            "clock_suspect": r["clock_suspect"],
            "device_ts": iso(r["device_ts"]),
            "battery": {"soc": r["soc"], "temp_c": r["temp_c"]},
            "gps": {"lat": r["lat"], "lon": r["lon"]},
        }
        for r in rows
    ]


# --------------------------------------------------------------------------- 3. overheat alerts

@app.get("/alerts")
async def alerts(request: Request,
                 status: Optional[Literal["open", "closed"]] = None,
                 device_id: Optional[str] = None,
                 limit: Optional[int] = Query(None, ge=1, le=10_000)):
    rows = await store.list_alerts(request.app.state.pool, status, device_id, limit)
    return [
        {
            "alert_id": r["alert_id"],
            "device_id": r["device_id"],
            "status": r["status"],
            "opened_at": iso(r["opened_at"]),
            "closed_at": iso(r["closed_at"]),
            "max_temp_c": r["max_temp_c"],
            "duration_s": r1(r["duration_s"]),
            "current_temp_c": r["current_temp_c"],
        }
        for r in rows
    ]


# --------------------------------------------------------------------------- operations / triage

@app.get("/devices/{device_id}/diagnostics")
async def device_diagnostics(request: Request, device_id: str):
    dev, last_msgs, rejections, rejection_counts, open_alert = await store.diagnostics(
        request.app.state.pool, device_id, OFFLINE_AFTER_S)
    if dev is None and not rejections:
        raise HTTPException(404, f"no valid or rejected messages ever seen from {device_id}")
    out = {
        "device_id": device_id,
        "server_now": iso(datetime.now(timezone.utc)),
        "rejections_by_reason": {r["reason"]: r["n"] for r in rejection_counts},
        "recent_rejections": [
            {"received_at": iso(r["received_at"]), "reason": r["reason"],
             "detail": r["detail"], "raw_body": r["raw_body"]}
            for r in rejections
        ],
        "recent_messages_by_arrival": [
            {"seq": m["seq"], "ts": iso(m["ts"]), "device_ts": iso(m["device_ts"]),
             "received_at": iso(m["received_at"]), "clock_suspect": m["clock_suspect"],
             "temp_c": m["temp_c"]}
            for m in last_msgs
        ],
        "open_alert": dict(open_alert, opened_at=iso(open_alert["opened_at"]),
                           closed_at=None) if open_alert else None,
    }
    if dev is not None:
        out.update({
            "status": "offline" if dev["offline"] else "online",
            "first_seen": iso(dev["first_seen"]),
            "last_seen": iso(dev["last_seen"]),
            "seconds_since_last_seen": round(float(dev["seconds_since_last_seen"]), 1),
            "latest_seq": dev["latest_seq"],
            "latest_ts": iso(dev["latest_ts"]),
            "hot_streak": dev["hot_streak"],
            "counters": {
                "stored": dev["msg_count"],
                "duplicates": dev["duplicate_count"],
                "out_of_order": dev["out_of_order_count"],
                "clock_suspect": dev["clock_suspect_count"],
            },
        })
    else:
        out["status"] = "never_accepted"
    return out


@app.get("/stats")
async def stats(request: Request):
    totals, rejected, alert_counts = await store.stats(request.app.state.pool, OFFLINE_AFTER_S)
    return {
        "devices": {"total": totals["devices"], "offline": totals["offline"]},
        "messages": {
            "stored": totals["stored"],
            "duplicates_dropped": totals["duplicates"],
            "out_of_order": totals["out_of_order"],
            "clock_suspect": totals["clock_suspect"],
            "rejected": {r["reason"]: r["n"] for r in rejected},
        },
        "alerts": {r["status"]: r["n"] for r in alert_counts},
        "since_process_start": dict(process_counters),
    }


@app.get("/healthz")
async def healthz(request: Request):
    try:
        await request.app.state.pool.fetchval("SELECT 1")
    except Exception as exc:
        return JSONResponse(status_code=503, content={"status": "db_unavailable", "error": str(exc)})
    return {"status": "ok"}


# --------------------------------------------------------------------------- dashboard
# The React app (web/) is built into WEB_DIR by the Docker image. It uses hash
# routes (/#/bus/bus-017), so it never collides with the API paths above.

if (WEB_DIR / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=WEB_DIR / "assets"), name="assets")


@app.get("/", include_in_schema=False)
async def dashboard():
    index = WEB_DIR / "index.html"
    if not index.exists():
        return JSONResponse({"message": "dashboard not built; API docs at /docs"})
    return FileResponse(index, headers={"Cache-Control": "no-cache"})
