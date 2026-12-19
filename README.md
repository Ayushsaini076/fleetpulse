# FleetPulse

Live fleet tracking and battery-overheat alerts for an electric-bus operator (about 200 buses).
Each bus's telematics device POSTs one JSON reading per second:

```json
{"device_id":"bus-017","seq":1042,"ts":"2026-12-18T10:00:03.250Z",
 "battery":{"soc":71.5,"temp_c":43.2},"gps":{"lat":12.9716,"lon":77.5946}}
```

> **Architecture:** diagrams, ingest flow, alert state machine, data model and scaling path are in
> [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Quick start

```bash
docker compose up --build
```

This starts three containers:

| service     | what it is                                                     | port                         |
|-------------|----------------------------------------------------------------|------------------------------|
| `db`        | PostgreSQL 16                                                  | `localhost:55432` (for psql) |
| `api`       | FastAPI service: `POST /ingest`, the read endpoints, and the dashboard | `localhost:8000`     |
| `simulator` | 200 simulated buses, 1 msg/s each (200 msg/s), covering every edge case below | —            |

**Open the dashboard: http://localhost:8000/**

Or use the API directly:

```bash
curl -s localhost:8000/devices | jq
curl -s "localhost:8000/devices/bus-003/telemetry?from=2026-12-18T09:00:00Z&to=2026-12-18T10:00:00Z" | jq
curl -s "localhost:8000/alerts?status=open" | jq
curl -s localhost:8000/stats | jq                      # counters: duplicates, rejected by reason, ...
curl -s localhost:8000/devices/bus-017/diagnostics | jq  # triage view of one bus
python3 scripts/smoke_test.py                          # end-to-end check of every required case
```

Unit tests (alert rule + validation) run in the API image:
`docker compose run --rm --no-deps api python -m pytest -q`

Interactive API docs are at http://localhost:8000/docs.

> The compose file pins the network subnet (`172.29.50.0/24`) so that `up` also works on hosts
> where a VPN route or exhausted Docker address pools block automatic network creation.
> If it clashes with something on your machine: `FLEET_SUBNET=10.123.0.0/24 docker compose up`.

## Dashboard

The dashboard is a React + Vite + TypeScript app in `web/`. The API image builds it in a
multi-stage Dockerfile and serves it at `/`, so no extra container or Node install is needed.
Routes are hash-based (`/#/bus/bus-017`), so they never collide with API paths.

**Fleet page** (refreshes every 2 s):
- **Summary tiles:** online / offline / overheating / warm / rejected in the last hour.
  Click one to filter the map and table.
- **Live map:** OpenStreetMap tiles, one dot per bus coloured by condition. Problem buses are
  drawn bigger and offline ones hollow, so the map doesn't rely on colour alone. Hover a dot for
  details; click it to open the bus.
- **Overheat alerts:** open alerts with a running duration and current temperature, plus recently
  closed ones.
- **Fleet table:** search box, filter chips, sortable columns. By default the worst buses come
  first: overheating, then offline, then warm, then hottest.

**Bus page** (`/#/bus/bus-017`):
- **Health check:** the triage steps below, answered automatically in plain English (offline and
  why, rejected messages and their reason, wrong clock, seq reset, overheating).
- **Current values:** temperature, charge, position (with an OpenStreetMap link) and message
  counters.
- **Range buttons:** 15 min, 1 h, 6 h or 24 h; longer ranges are downsampled on the server.
- **Temperature chart:** dashed lines at the 55 °C / 50 °C thresholds, shaded alert periods,
  and gaps where no data arrived.
- **Charge chart** (separate axis), **route map**, and **this bus's alerts**.
- **Readings as a table** (the same data as the charts) and **Diagnostics:** rejected messages
  with raw bodies, and the last messages in arrival order with device clock vs server clock.

Status is always shown as icon + label + colour, and light and dark mode follow the OS.
The map tiles need internet access. Everything else works offline.

**Working on the frontend** with hot reload (Node 18+). The API keeps running in Docker:

```bash
cd web && npm install && npm run dev     # http://localhost:5173, API calls proxied to :8000
```

## API

### `GET /devices`: every bus right now

```json
[{"device_id":"bus-017","last_seen":"2026-12-18T10:00:03.251Z","status":"online",
  "battery":{"soc":71.5,"temp_c":43.2},"gps":{"lat":12.9716,"lon":77.5946}}]
```

* `battery` and `gps` come from the reading with the **newest `ts`**, not from the message
  that arrived last.
* `last_seen` is the **server's** receive time of the most recent valid message from that bus.
  Online/offline is based on it: `offline` if nothing has arrived for 5 minutes
  (`OFFLINE_AFTER_SECONDS`). It is server time on purpose. A bus whose clock says 1970 is
  still sending, and it must not look offline.
* Status is computed at query time against the database clock, so no background job is needed
  and it cannot go stale.
* Extra fields (the brief's fields are unchanged): `last_seen_ago_s`, `latest_ts`, `condition`
  (`overheat` / `offline` / `warm` / `ok`) and `open_alert`.
* Optional filters: `?status=offline`, `?condition=overheat`, `?q=017`, and
  `?sort=severity|temp|soc|last_seen`.

### `GET /devices/{id}`: one bus, with a health check

This returns the same fields as above, plus counters and a `health` list of plain-English findings, for example:
`{"level":"serious","title":"Offline for 28 min","detail":"No valid message for 28 min. Nothing is arriving at all: check the bus's power, modem / SIM and network coverage at its last position (12.9997, 77.5924)."}`

### `GET /summary`

Fleet counts for the dashboard tiles: online, offline, overheating, warm, and rejected in the
last hour.

### `GET /devices/{id}/telemetry?from=...&to=...`: one bus's history

Returns readings with `from <= ts < to`, ordered by `ts`. Times are ISO-8601 with a timezone,
`now`, or relative times like `-30m`. You can also use the shortcut `?last=15m` (or `1h`, `24h`).
If you leave them out, you get the last hour. `?every=1m` returns one row per minute (average
temperature, peak `temp_c_max`, average charge, last position), so a day of history stays small. The window can be at most 7 days, and `limit`
defaults to 10,000 rows (100,000 max). An unknown bus returns `404`.
Each row also carries `received_at`, `device_ts` (exactly what the device sent) and
`clock_suspect`.

### `GET /alerts[?status=open|closed]`: overheat alerts

```json
[{"alert_id":7,"device_id":"bus-017","status":"open","opened_at":"2026-12-18T10:04:12.000Z",
  "closed_at":null,"max_temp_c":58.1}]
```

Sorted newest first. Any other `status` value returns `422`. Extra fields are `duration_s` (so far,
for open alerts) and `current_temp_c`. Optional filters are `?device_id=bus-017` and `?limit=50`.

### Extra endpoints for operations

* `POST /ingest` returns `200 {"result":"stored"|"duplicate", ...}`, `400 {"error":<reason>}` for a
  rejected message, or `503` if storage is down (the device should retry, which is safe because of
  dedupe).
* `GET /stats` returns fleet-wide counters: stored, duplicates dropped, out-of-order, clock-suspect,
  rejected by reason, and open/closed alerts.
* `GET /devices/{id}/diagnostics` is everything needed to triage one bus (see below).
* `GET /healthz` checks that the API can reach the database.

## Why PostgreSQL

* **Correctness needs transactions and constraints, and Postgres has both.** The hard parts of
  this system are not storage volume. They are "stored once", "at most one open alert per bus"
  and an alert state machine that must not double-fire. In Postgres each of these is one line:
  * a primary key on `(device_id, seq)` plus `INSERT ... ON CONFLICT DO NOTHING` gives idempotent
    ingest;
  * a partial unique index `ON alerts(device_id) WHERE status='open'` makes a second open alert
    for the same bus impossible, even with a bug or concurrent writers;
  * `SELECT ... FOR UPDATE` on the bus's `devices` row serialises the readings of one bus, so the
    streak counter is never raced, while different buses proceed in parallel.
* **The load is small for Postgres.** 200 buses × 1 msg/s = 200 inserts/s
  (~17 M rows/day). One Postgres instance handles that with plenty of headroom.
* **One store for both kinds of query.** The "latest state" table and alerts are relational. The
  history is a time-range scan on an `(device_id, ts)` index. Plain SQL also makes ad-hoc triage
  queries easy (see below).
* **Boring and well understood.** It is easy to run, back up and hire for.

What I'd add at real scale: time partitioning of `telemetry` (daily partitions with
`pg_partman`, or the TimescaleDB extension with compression) and a retention policy. Partitioned
unique keys must include the time column, so the dedupe key would become `(device_id, seq, ts)`.
That still catches true duplicates, because a re-sent message carries the same `ts`.
I rejected a pure time-series database (InfluxDB etc.): it has no transactions or unique
constraints, so dedupe and the alert state machine would have to live in application code.
I rejected Redis-only as well: it is not durable enough to be the system of record for history.

## How each required case is handled

| Case | What happens |
|---|---|
| Same message twice (same `device_id` + `seq`) | `INSERT ... ON CONFLICT (device_id, seq) DO NOTHING`. The second copy is not stored, does not re-run the alert rule, and returns `{"result":"duplicate"}` with HTTP 200, so the device stops retrying. It counts as a sign of life (`last_seen`) and increments `duplicate_count`. |
| Out of order | Stored, so it appears in history at its correct `ts`. "Latest" only moves forward: a reading becomes latest only if its `(ts, seq)` is newer than the current latest. Late readings are counted (`out_of_order_count`) and **do not feed the alert streak**: the streak is about consecutive readings in time order, and newer readings have already been evaluated. |
| Wrong device clock (1970, a day ahead) | **Stored, flagged, counted and logged.** The device's `ts` is trusted only inside a window: at most 24 h in the past (so legitimately buffered readings, e.g. after a tunnel, keep their real time) and at most 5 min in the future. Outside that window the server receive time becomes the effective `ts`, `clock_suspect=true` is set, the original value is kept in `device_ts`, `clock_suspect_count` is incremented and a warning is logged. Without this, a single "+1 day" reading would freeze that bus's latest state for 24 hours, and 1970 readings would be invisible in any sensible history query. Both windows are configurable. |
| Malformed JSON / `battery` missing | Rejected with `400 {"error":"malformed_json"|"missing_battery"|...}`. The rejection is written to `rejected_messages` (reason, detail, best-effort `device_id`, first 2 KB of the body) and counted in an in-process counter too, so it is counted even if the DB is down. Validation is strict: types, finite numbers (no `NaN`), `soc` 0–100, valid lat/lon, timezone-aware `ts`. The request handler never raises on bad input, so the service keeps running. |
| A device goes silent | `status` becomes `offline` once `now() - last_seen > 5 min`. The simulator stops `bus-017` after 2 minutes, so it shows `offline` about 7 minutes after `up`. |

### Alert rule

It is implemented as a pure function (`api/app/alerts.py`) and unit-tested, including the
example from the brief:

* Every in-order reading with `temp_c > 55` increments `hot_streak`; any other reading resets it.
* If there is no open alert and `hot_streak >= 3`, **open** an alert. `opened_at` is the `ts` of
  that third reading, and `max_temp_c` is the peak of the streak.
* While an alert is open, readings `>= 50` keep it open and raise `max_temp_c` if hotter. A
  reading `< 50` **closes** it (`closed_at` = that reading's `ts`).
* Exactly 55 is not "above 55", and exactly 50 is not "below 50".
* The database enforces "one open alert per bus". An hour of heat is one alert whose
  `max_temp_c` keeps rising.
* `54, 56, 57, 58` opens at 58. `56, 52, 53` keep it open. `49` closes it.

### What the simulator does

There are 200 buses (`bus-001` … `bus-200`, the operator's full fleet) driving loops around
Bengaluru. Set `NUM_BUSES` in `docker-compose.yml` to change it; `NUM_BUSES: "20"` gives the
brief's minimum. Most buses are normal, and these have a job:

| bus | role | expected |
|---|---|---|
| bus-003 | every 60 s plays `54,56,57,58,56,52,53,49` | one alert per cycle: opens at 58, closes at 49, max 58 |
| bus-004 | a single 63 °C reading every 45 s | **no** alert (glitch) |
| bus-005 | every 10th message sent twice | stored once, `duplicates_dropped` grows |
| bus-006 | every 15 s holds a message back and sends it after its successor | stored, `out_of_order` grows, latest unaffected |
| bus-007 | every 20th `ts` is in 1970 | stored with `clock_suspect` |
| bus-008 | every 20th `ts` is a day in the future | stored with `clock_suspect` |
| bus-009 | every 20th message is truncated JSON, another every 20th has no `battery` | rejected (400) and counted |
| bus-010 | 3 min above 55 with occasional dips to 52.5, then 48 | exactly **one** alert per 10-min cycle, no flapping |
| bus-017 | stops sending after 120 s | `offline` 5 min later |

Every 30 s the simulator logs its request rate and latency percentiles, how late any bus woke up
against its 1-second schedule (`FALLING BEHIND` if it ever passes 1 s), and the running totals of
what it sent and how the API answered: `docker compose logs -f simulator`.

### Load at 200 buses (measured)

These numbers come from the full stack on one laptop, with a single API process, at a steady 200 msg/s:

| | |
|---|---|
| ingest latency | p50 ≈ 11 ms, p95 ≈ 25–40 ms, p99 ≈ 45–90 ms (the first 30 s after start is slower while connections warm up) |
| schedule lag | ≤ ~20 ms, so every bus really sends once per second |
| CPU | API ≈ 45% of one core, Postgres ≈ 35%, simulator ≈ 60% |
| dashboard queries | `/devices` (200 rows) ≈ 20 ms, `/summary` ≈ 5 ms, 24 h history with `every=5m` ≈ 85 ms |
| storage | ≈ 175 bytes/reading including indexes, so ≈ 3 GB/day at 200 msg/s |

That leaves about 2× headroom in one API process. For more buses, run more uvicorn workers
(`--workers N`, which works as is because all per-bus state and locking live in Postgres) and
add time partitioning plus retention for `telemetry` (see *Why PostgreSQL*). One thing to know
with several workers: the `since_process_start` counters in `/stats` count per worker, while the
database-backed counters stay fleet-wide.

> If `curl localhost:8000/...` takes about 200 ms per call, that is your machine resolving
> `localhost` to IPv6 first. Use `127.0.0.1` to see real response times.

## Triage: "bus-017 stopped showing data at 10:00. How do you find out why?"

**Quickest way:** open http://localhost:8000/#/bus/bus-017. The health check at the top runs
the steps below automatically and says which case it is. Then pick a range that includes 10:00
to see the last readings before it went quiet.

The first question is: **did data stop arriving, or did it arrive and get rejected or hidden?**
The diagnostics endpoint answers that in one call:

```bash
curl -s localhost:8000/devices/bus-017/diagnostics | jq
```

It returns `status`, `last_seen` / `seconds_since_last_seen`, `latest_ts`, the last 5 messages
by **arrival** order (with `device_ts` vs `received_at`), per-bus counters (stored, duplicates,
out-of-order, clock-suspect), and the last 10 rejections with reason and raw body.

Read it like this:

1. **Is it just bus-017, or many buses?** Check `GET /stats` (`devices.offline`) and
   `GET /devices`. If many buses stopped at 10:00, the problem is on our side or in the network
   (API, DB, ingress, cellular carrier) and not in the bus. Check `docker compose ps`,
   `GET /healthz`, `docker compose logs api | grep -E "ERROR|storage"`, and
   `since_process_start["error.storage"]` in `/stats`.
2. **`last_seen` stopped at about 10:00 and there are no recent rejections**, so nothing is
   reaching us from that bus. It is a device, power or connectivity problem. Look at its last
   readings for clues:
   `GET /devices/bus-017/telemetry?from=2026-12-18T09:45:00Z&to=2026-12-18T10:05:00Z`
   * `soc` going toward 0 means the battery ran flat or the bus was switched off;
   * a GPS position at the depot means it was parked for the night;
   * a GPS position in a known dead zone (tunnel, underground depot) means it may come back and
     flush buffered readings;
   * `temp_c` climbing, or an open alert, could mean a thermal shutdown.
   Then go to the device side: modem / SIM status, the device's own logs, the operator.
3. **`last_seen` is fresh but `recent_rejections` is filling up**: the bus is sending, but we
   refuse its messages. The `reason` and `raw_body` say why (typical cause: a firmware update
   renamed a field, so every message is `missing_battery`). Fleet-wide:
   `SELECT reason, device_id, count(*) FROM rejected_messages WHERE received_at > now() - interval '1 hour' GROUP BY 1,2;`
4. **`last_seen` is fresh and messages are stored, but the bus's position doesn't update**:
   * `duplicate_count` rising fast: the device probably **rebooted and reset `seq`**, so its new
     messages collide with old `(device_id, seq)` keys and are dropped as duplicates. See
     "Known limitations".
   * `out_of_order_count` rising and `latest_ts` frozen: the device clock jumped **backwards**
     by less than 24 h, so new readings look older than the stored latest. Compare `device_ts`
     to `received_at` in `recent_messages_by_arrival`.
   * `clock_suspect_count` rising: the clock is wildly off. The data is still stored (with
     server time) and still visible, but the device needs NTP or GPS-time fixed.
5. **Look at the raw evidence** when needed:
   * API log lines carry the device id (`docker compose logs api | grep bus-017`): clock
     warnings, alert open/close, rejections.
   * psql: `psql postgresql://fleet:fleet@localhost:55432/fleet`
     ```sql
     -- arrival gaps for the bus around 10:00
     SELECT received_at, seq, device_ts, clock_suspect,
            received_at - lag(received_at) OVER (ORDER BY received_at) AS gap
     FROM telemetry WHERE device_id = 'bus-017'
       AND received_at BETWEEN '2026-12-18 09:50Z' AND '2026-12-18 10:10Z'
     ORDER BY received_at;
     ```
     A gap in `seq` tells you whether the device generated readings we never received (network
     loss) or stopped generating them (device off).

## Project layout

```
docker-compose.yml
api/
  Dockerfile          multi-stage: builds web/, then the Python API that serves it
  app/main.py         HTTP endpoints (+ serves the dashboard at /)
  app/store.py        ingest transaction + queries
  app/alerts.py       alert rule (pure function)
  app/health.py       plain-English health check for one bus (pure function)
  app/validation.py   message parsing / validation, clock sanity window
  app/schema.sql      tables and indexes (applied on startup, idempotent)
  tests/              pytest unit tests
web/                  React + Vite + TypeScript dashboard
  src/App.tsx               fleet page + routing
  src/components/           map, table, alerts panel, bus detail, charts, status badges
  src/api.ts                typed API client
simulator/simulator.py  200 fake buses (NUM_BUSES), including the edge-case roles
scripts/smoke_test.py   end-to-end check against a running stack (stdlib only)
docs/ARCHITECTURE.md    architecture, diagrams, design decisions
```

## Known limitations and next steps

* **`seq` reset on device reboot** would make new messages look like duplicates. The fix is to
  have devices send a `boot_id` (or epoch) and dedupe on `(device_id, boot_id, seq)`. Until then,
  a spike in `duplicate_count` while `last_seen` is fresh is the tell (triage step 4).
* **Late readings don't affect alerts.** A hot reading that arrives out of order is stored but
  not used to open an alert retroactively. Recomputing the streak from history on late arrival
  is possible if the business wants it.
* **Offline is a status, not a notification.** `GET /devices` shows it. Pushing it (webhook,
  pager) would be a small background job that compares `last_seen` and records transitions.
* **Alert notifications** are also pull-only (`GET /alerts`) plus a log line. The next step is a
  webhook or queue on open/close.
* **No authentication** on ingest or reads. Real devices should authenticate (mTLS or per-device
  tokens), and the token should be checked against `device_id`.
* **Scaling past one API process.** The ingest path is stateless apart from the per-bus row lock
  in Postgres, so more uvicorn workers or replicas behind a load balancer work as they are.
  Telemetry partitioning and retention are described above.
