"""Database access: the ingest transaction and the read queries."""
import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

import asyncpg

from .alerts import evaluate
from .validation import Message, effective_ts

log = logging.getLogger("store")

SCHEMA = (Path(__file__).parent / "schema.sql").read_text()


async def init_schema(pool: asyncpg.Pool) -> None:
    async with pool.acquire() as conn:
        # Advisory lock so several API replicas starting at once don't race.
        await conn.execute("SELECT pg_advisory_lock(424242)")
        try:
            await conn.execute(SCHEMA)
        finally:
            await conn.execute("SELECT pg_advisory_unlock(424242)")


async def ingest(pool: asyncpg.Pool, msg: Message, received_at: datetime) -> dict:
    """Store one valid message and run the alert rule. Returns a small result dict."""
    ts, clock_suspect = effective_ts(msg.ts, received_at)
    if clock_suspect:
        log.warning("clock_suspect device=%s seq=%s device_ts=%s received_at=%s",
                    msg.device_id, msg.seq, msg.ts.isoformat(), received_at.isoformat())

    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "INSERT INTO devices (device_id, first_seen, last_seen) VALUES ($1, $2, $2) "
            "ON CONFLICT (device_id) DO NOTHING",
            msg.device_id, received_at)
        # Serialise all work for this bus: streak counting and alert state depend on order.
        dev = await conn.fetchrow(
            "SELECT latest_ts, latest_seq, hot_streak, streak_max_temp "
            "FROM devices WHERE device_id = $1 FOR UPDATE",
            msg.device_id)

        inserted = await conn.fetchval(
            "INSERT INTO telemetry (device_id, seq, ts, device_ts, received_at, clock_suspect, "
            "                       soc, temp_c, lat, lon) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10) "
            "ON CONFLICT (device_id, seq) DO NOTHING RETURNING true",
            msg.device_id, msg.seq, ts, msg.ts, received_at, clock_suspect,
            msg.soc, msg.temp_c, msg.lat, msg.lon)

        if not inserted:
            # Same device_id + seq already stored: a retry/duplicate. The bus is
            # evidently alive, so it still counts for last_seen.
            await conn.execute(
                "UPDATE devices SET last_seen = GREATEST(last_seen, $2), last_duplicate_at = $2, "
                "duplicate_count = duplicate_count + 1 WHERE device_id = $1",
                msg.device_id, received_at)
            return {"result": "duplicate"}

        is_newest = dev["latest_ts"] is None or (ts, msg.seq) > (dev["latest_ts"], dev["latest_seq"])

        if not is_newest:
            # Stored for history, but it neither changes "latest" state nor the
            # alert streak (the streak is about consecutive readings in time
            # order, and newer readings have already been evaluated).
            await conn.execute(
                "UPDATE devices SET last_seen = GREATEST(last_seen, $2), "
                "msg_count = msg_count + 1, out_of_order_count = out_of_order_count + 1, "
                "clock_suspect_count = clock_suspect_count + $3::int "
                "WHERE device_id = $1",
                msg.device_id, received_at, int(clock_suspect))
            return {"result": "stored", "out_of_order": True, "clock_suspect": clock_suspect}

        open_alert = await conn.fetchrow(
            "SELECT alert_id FROM alerts WHERE device_id = $1 AND status = 'open'",
            msg.device_id)
        decision = evaluate(dev["hot_streak"], dev["streak_max_temp"],
                            open_alert is not None, msg.temp_c)

        if decision.action == "open":
            alert_id = await conn.fetchval(
                "INSERT INTO alerts (device_id, status, opened_at, max_temp_c, open_seq) "
                "VALUES ($1, 'open', $2, $3, $4) RETURNING alert_id",
                msg.device_id, ts, decision.max_temp_c, msg.seq)
            log.warning("ALERT OPEN id=%s device=%s temp=%.1f", alert_id, msg.device_id, msg.temp_c)
        elif decision.action == "update":
            await conn.execute(
                "UPDATE alerts SET max_temp_c = GREATEST(max_temp_c, $2) WHERE alert_id = $1",
                open_alert["alert_id"], decision.max_temp_c)
        elif decision.action == "close":
            await conn.execute(
                "UPDATE alerts SET status = 'closed', closed_at = $2, close_seq = $3 "
                "WHERE alert_id = $1",
                open_alert["alert_id"], ts, msg.seq)
            log.warning("ALERT CLOSED id=%s device=%s temp=%.1f",
                        open_alert["alert_id"], msg.device_id, msg.temp_c)

        await conn.execute(
            "UPDATE devices SET last_seen = GREATEST(last_seen, $2), "
            "latest_seq = $3, latest_ts = $4, soc = $5, temp_c = $6, lat = $7, lon = $8, "
            "hot_streak = $9, streak_max_temp = $10, msg_count = msg_count + 1, "
            "clock_suspect_count = clock_suspect_count + $11::int "
            "WHERE device_id = $1",
            msg.device_id, received_at, msg.seq, ts, msg.soc, msg.temp_c, msg.lat, msg.lon,
            decision.hot_streak, decision.streak_max_temp, int(clock_suspect))

    return {"result": "stored", "clock_suspect": clock_suspect, "alert": decision.action}


async def record_rejection(pool: asyncpg.Pool, reason: str, detail: str,
                           device_id: Optional[str], raw: bytes) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO rejected_messages (reason, detail, device_id, raw_body) "
            "VALUES ($1, $2, $3, $4)",
            reason, detail or None, device_id,
            raw[:2048].decode("utf-8", errors="replace").replace("\x00", ""))


DEVICE_SELECT = (
    "SELECT d.device_id, d.last_seen, d.soc, d.temp_c, d.lat, d.lon, d.latest_ts, "
    "       EXTRACT(EPOCH FROM (now() - d.last_seen))::float8 AS ago_s, "
    "       (now() - d.last_seen) > make_interval(secs => $1) AS offline, "
    "       a.alert_id, a.opened_at, a.max_temp_c, "
    "       EXTRACT(EPOCH FROM (now() - a.opened_at))::float8 AS alert_age_s "
    "FROM devices d LEFT JOIN alerts a ON a.device_id = d.device_id AND a.status = 'open' "
)


async def list_devices(pool: asyncpg.Pool, offline_after_s: int):
    return await pool.fetch(DEVICE_SELECT + "ORDER BY d.device_id", offline_after_s)


async def get_device(pool: asyncpg.Pool, device_id: str, offline_after_s: int):
    return await pool.fetchrow(DEVICE_SELECT + "WHERE d.device_id = $2", offline_after_s, device_id)


async def device_exists(pool: asyncpg.Pool, device_id: str) -> bool:
    return bool(await pool.fetchval("SELECT 1 FROM devices WHERE device_id = $1", device_id))


async def telemetry(pool: asyncpg.Pool, device_id: str, start: datetime, end: datetime, limit: int):
    return await pool.fetch(
        "SELECT seq, ts, device_ts, received_at, clock_suspect, soc, temp_c, lat, lon "
        "FROM telemetry WHERE device_id = $1 AND ts >= $2 AND ts < $3 "
        "ORDER BY ts, seq LIMIT $4",
        device_id, start, end, limit)


async def telemetry_bucketed(pool: asyncpg.Pool, device_id: str, start: datetime, end: datetime,
                             every: timedelta, limit: int):
    """One row per time bucket: average and peak temperature, average SOC, last position."""
    return await pool.fetch(
        "SELECT date_bin($4::interval, ts, TIMESTAMPTZ '2000-01-01') AS bucket, count(*) AS n, "
        "       avg(temp_c) AS temp_avg, max(temp_c) AS temp_max, avg(soc) AS soc_avg, "
        "       (array_agg(lat ORDER BY ts DESC))[1] AS lat, (array_agg(lon ORDER BY ts DESC))[1] AS lon "
        "FROM telemetry WHERE device_id = $1 AND ts >= $2 AND ts < $3 "
        "GROUP BY 1 ORDER BY 1 LIMIT $5",
        device_id, start, end, every, limit)


async def list_alerts(pool: asyncpg.Pool, status: Optional[str], device_id: Optional[str],
                      limit: Optional[int]):
    return await pool.fetch(
        "SELECT a.*, d.temp_c AS current_temp_c, "
        "       EXTRACT(EPOCH FROM (COALESCE(a.closed_at, now()) - a.opened_at))::float8 AS duration_s "
        "FROM alerts a LEFT JOIN devices d ON d.device_id = a.device_id "
        "WHERE ($1::text IS NULL OR a.status = $1) AND ($2::text IS NULL OR a.device_id = $2) "
        "ORDER BY a.opened_at DESC, a.alert_id DESC LIMIT $3",
        status, device_id, limit)


async def health_inputs(pool: asyncpg.Pool, device_id: str, offline_after_s: int):
    return await pool.fetchrow(
        "SELECT "
        "  (SELECT count(*) FROM telemetry WHERE device_id = $1 AND ts > now() - interval '10 min') AS stored_10m, "
        "  (SELECT count(*) FROM telemetry WHERE device_id = $1 AND received_at > now() - interval '10 min' "
        "                                     AND clock_suspect AND ts > now() - interval '10 min') AS clock_suspect_10m, "
        "  (SELECT COALESCE(jsonb_object_agg(reason, n), '{}'::jsonb)::text FROM ("
        "     SELECT reason, count(*) AS n FROM rejected_messages "
        "     WHERE device_id = $1 AND received_at > now() - interval '10 min' GROUP BY reason) r) AS rejected_10m, "
        "  (SELECT count(*) FROM devices WHERE device_id <> $1 "
        "     AND (now() - last_seen) > make_interval(secs => $2)) AS other_offline, "
        "  d.duplicate_count, d.msg_count, d.out_of_order_count, d.clock_suspect_count, d.first_seen, "
        "  COALESCE(d.last_duplicate_at > now() - interval '10 min', false) AS duplicate_recent, "
        "  EXTRACT(EPOCH FROM (d.last_seen - d.latest_ts))::float8 AS latest_lag_s "
        "FROM devices d WHERE d.device_id = $1",
        device_id, offline_after_s)


async def summary(pool: asyncpg.Pool, offline_after_s: int):
    return await pool.fetchrow(
        "SELECT count(*) AS total, "
        "  count(*) FILTER (WHERE (now() - last_seen) > make_interval(secs => $1)) AS offline, "
        "  count(*) FILTER (WHERE (now() - last_seen) <= make_interval(secs => $1) "
        "                   AND temp_c >= 50) AS warm, "
        "  (SELECT count(*) FROM alerts WHERE status = 'open') AS open_alerts, "
        "  (SELECT count(*) FROM rejected_messages WHERE received_at > now() - interval '1 hour') AS rejected_1h "
        "FROM devices",
        offline_after_s)


async def diagnostics(pool: asyncpg.Pool, device_id: str, offline_after_s: int):
    dev = await pool.fetchrow(
        "SELECT *, now() AS server_now, "
        "       EXTRACT(EPOCH FROM (now() - last_seen)) AS seconds_since_last_seen, "
        "       (now() - last_seen) > make_interval(secs => $2) AS offline "
        "FROM devices WHERE device_id = $1",
        device_id, offline_after_s)
    last_msgs = await pool.fetch(
        "SELECT seq, ts, device_ts, received_at, clock_suspect, temp_c "
        "FROM telemetry WHERE device_id = $1 ORDER BY received_at DESC LIMIT 5",
        device_id)
    rejections = await pool.fetch(
        "SELECT received_at, reason, detail, raw_body FROM rejected_messages "
        "WHERE device_id = $1 ORDER BY received_at DESC LIMIT 10",
        device_id)
    rejection_counts = await pool.fetch(
        "SELECT reason, count(*) AS n FROM rejected_messages WHERE device_id = $1 GROUP BY reason",
        device_id)
    open_alert = await pool.fetchrow(
        "SELECT * FROM alerts WHERE device_id = $1 AND status = 'open'", device_id)
    return dev, last_msgs, rejections, rejection_counts, open_alert


async def stats(pool: asyncpg.Pool, offline_after_s: int):
    totals = await pool.fetchrow(
        "SELECT count(*) AS devices, "
        "       count(*) FILTER (WHERE (now() - last_seen) > make_interval(secs => $1)) AS offline, "
        "       COALESCE(sum(msg_count), 0) AS stored, "
        "       COALESCE(sum(duplicate_count), 0) AS duplicates, "
        "       COALESCE(sum(out_of_order_count), 0) AS out_of_order, "
        "       COALESCE(sum(clock_suspect_count), 0) AS clock_suspect "
        "FROM devices",
        offline_after_s)
    rejected = await pool.fetch(
        "SELECT reason, count(*) AS n FROM rejected_messages GROUP BY reason ORDER BY reason")
    alerts = await pool.fetch("SELECT status, count(*) AS n FROM alerts GROUP BY status")
    return totals, rejected, alerts
