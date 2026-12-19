# FleetPulse: Architecture

Live fleet tracking and battery-overheat alerting for an electric-bus operator with about
200 buses. Each bus sends one JSON reading per second.

This document explains **how the system is put together and why**. For running it, the API
reference and the triage guide, see the [README](../README.md).

---

## 1. Requirements that shape the design

| Requirement | What it forces |
|---|---|
| 200 buses × 1 msg/s = **200 writes/s**, ~17 M readings/day | An append-heavy store with a time index, and a retention plan |
| "Latest state of every bus" | A per-bus row updated on every reading, not a scan of history |
| "One bus's history between two times" | An index on `(device_id, ts)` |
| Overheat alert: **3 readings in a row** above 55, close below 50, **at most one open** per bus | Per-bus state that must be updated in order and atomically |
| Same message twice → **stored once** | An idempotency key: `(device_id, seq)` |
| Out-of-order → stored, "latest" uses the **newest ts** | "Latest" only moves forward; late readings go to history only |
| Wrong device clock → **not silently lost** | Keep the raw value, use a trusted time instead, flag and count it |
| Malformed / no battery → **rejected and counted**, service keeps running | Strict validation that never throws, and a rejections table |
| Silent for 5 min → **offline** | "Last heard from" based on **server** time, not device time |

---

## 2. System overview

```mermaid
flowchart LR
    subgraph Buses["Buses (simulated: 200)"]
        SIM["simulator<br/>Python asyncio + httpx<br/>1 msg/s per bus"]
    end

    subgraph API["api container"]
        direction TB
        ING["POST /ingest<br/>validate, dedupe, alert rule"]
        READ["Read API<br/>/devices, /devices/{id}, /telemetry,<br/>/alerts, /summary, /stats"]
        WEB["Dashboard<br/>React build served at /"]
    end

    DB[("PostgreSQL 16<br/>telemetry, devices,<br/>alerts, rejected_messages")]

    OPS["Operator browser"]

    SIM -- "HTTP POST JSON" --> ING
    ING -- "one transaction per message" --> DB
    READ -- "SQL" --> DB
    OPS -- "GET / (static files)" --> WEB
    OPS -- "polls every 2–5 s" --> READ
```

Three containers, started by `docker compose up`:

| Container | Technology | Role |
|---|---|---|
| `db` | PostgreSQL 16 | System of record: history, latest state, alerts, rejections |
| `api` | Python 3.12, FastAPI, asyncpg, uvicorn | Ingest, read API, and it also serves the built dashboard |
| `simulator` | Python 3.12, asyncio, httpx | 200 fake buses, including the edge-case buses |

The dashboard (React + Vite + TypeScript) is built in the first stage of the `api` image's
multi-stage Dockerfile and copied in as static files. There is **no separate frontend server**
in production.

---

## 3. Ingest path

All the correctness rules are enforced in a single short transaction per message.

```mermaid
sequenceDiagram
    autonumber
    participant Bus
    participant API as API /ingest
    participant DB as PostgreSQL

    Bus->>API: POST {device_id, seq, ts, battery, gps}
    API->>API: parse + validate (types, ranges, NaN, timezone)
    alt invalid
        API->>DB: INSERT rejected_messages (reason, raw body)
        API-->>Bus: 400 {"error": reason}
    else valid
        API->>API: effective_ts = device ts if plausible, else server time (flag clock_suspect)
        API->>DB: BEGIN
        API->>DB: ensure devices row, then SELECT ... FOR UPDATE (per-bus lock)
        API->>DB: INSERT telemetry ON CONFLICT (device_id, seq) DO NOTHING
        alt already stored
            API->>DB: devices.duplicate_count += 1, refresh last_seen
            API->>DB: COMMIT
            API-->>Bus: 200 {"result": "duplicate"}
        else new reading
            alt (ts, seq) newer than devices.latest
                API->>API: evaluate alert rule (pure function)
                API->>DB: open / update / close alert
                API->>DB: UPDATE devices latest state, streak, counters
            else late reading
                API->>DB: devices.out_of_order_count += 1 (history only)
            end
            API->>DB: COMMIT
            API-->>Bus: 200 {"result": "stored"}
        end
    end
```

Key points:

* **Per-bus serialisation.** `SELECT ... FOR UPDATE` on the bus's `devices` row means two
  readings of the same bus are never evaluated concurrently, so the streak counter can't race.
  Different buses don't block each other.
* **Idempotency.** The primary key `(device_id, seq)` makes a retried or duplicated message a
  no-op. It answers `200 duplicate` (not an error), so the device stops retrying.
* **"Latest" only moves forward.** A reading becomes the latest only if its `(ts, seq)` is
  greater than the stored latest. Late readings still go into history at their real time.
* **Failure behaviour.** A storage error returns `503`. The device should retry, and dedupe
  makes that safe. Writing a rejection is best-effort and can never take the endpoint down.

### Device clock handling

```mermaid
flowchart TD
    A["device ts"] --> B{"within 24 h past<br/>and 5 min future<br/>of server time?"}
    B -- yes --> C["ts = device ts<br/>(keeps buffered readings at their real time)"]
    B -- no --> D["ts = server receive time<br/>clock_suspect = true<br/>device_ts kept as sent<br/>counter + warning log"]
```

Why not just trust the device? A single reading stamped **one day in the future** would become
the "latest" and freeze that bus's live state for 24 hours. A reading stamped **1970** would be
invisible in any normal history query. Both windows are configurable
(`CLOCK_MAX_PAST_SECONDS`, `CLOCK_MAX_FUTURE_SECONDS`).

---

## 4. Overheat alert rule

The rule is implemented as a **pure function** (`api/app/alerts.py`) and unit-tested on its own.
The database only stores its result.

```mermaid
stateDiagram-v2
    direction LR
    [*] --> Normal
    Normal --> Heating: reading above 55
    Heating --> Heating: reading above 55 (streak 2)
    Heating --> Normal: reading 55 or below (streak reset)
    Heating --> AlertOpen: 3rd reading in a row above 55
    AlertOpen --> AlertOpen: reading 50 or above (track peak)
    AlertOpen --> Normal: reading below 50 (alert closed)
```

| Rule | Where it's enforced |
|---|---|
| 3 consecutive readings above 55 open an alert | `evaluate()`; the streak is stored in `devices.hot_streak` |
| Close below 50 (hysteresis 50–55 prevents flapping) | `evaluate()` |
| At most one open alert per bus | `evaluate()` **and** a partial unique index `alerts(device_id) WHERE status='open'` |
| An hour of heat is one alert, not 3,600 | Same as above; `max_temp_c` is raised with `GREATEST()` |
| Only in-order readings count toward the streak | The ingest path skips the rule for late readings |

Example from the brief: `54, 56, 57, 58` opens the alert at 58. `56, 52, 53` keep it open.
`49` closes it.

---

## 5. Data model

```mermaid
erDiagram
    devices ||--o{ telemetry : "has readings"
    devices ||--o{ alerts : "has alerts"
    devices |o--o{ rejected_messages : "best-effort link"

    telemetry {
        text device_id PK
        bigint seq PK
        timestamptz ts "effective time, indexed with device_id"
        timestamptz device_ts "as sent"
        timestamptz received_at "server time"
        boolean clock_suspect
        float soc
        float temp_c
        float lat
        float lon
    }
    devices {
        text device_id PK
        timestamptz last_seen "server time, drives online/offline"
        timestamptz latest_ts
        bigint latest_seq
        float soc
        float temp_c
        float lat
        float lon
        int hot_streak "alert rule state"
        float streak_max_temp
        bigint msg_count
        bigint duplicate_count
        bigint out_of_order_count
        bigint clock_suspect_count
        timestamptz last_duplicate_at
    }
    alerts {
        bigserial alert_id PK
        text device_id "unique while status is open"
        text status "open or closed"
        timestamptz opened_at
        timestamptz closed_at
        float max_temp_c
    }
    rejected_messages {
        bigserial id PK
        timestamptz received_at
        text reason
        text detail
        text device_id "if readable"
        text raw_body "first 2 KB"
    }
```

Design notes:

* **`devices` is the "now" table.** `GET /devices` reads 200 rows and never scans history.
  It also holds the alert-rule state and the per-bus counters. These counters are updated
  inside the row that is already locked, so the hot path has no shared global counter row.
* **Online/offline is not stored.** It is computed at query time as
  `now() - last_seen > 5 min` using the database clock, so it can never go stale and needs no
  background job.
* **The schema is applied at API startup** (`schema.sql`, idempotent, under an advisory lock so
  several replicas can start at once).

### Why PostgreSQL

The hard parts are correctness guarantees, not raw volume, and Postgres gives them as built-in
features: a primary key for dedupe, a partial unique index for "one open alert", row locks for
per-bus ordering, and transactions for all of it together. 200 writes/s is light load for it.
A time-series-only database would push dedupe and the alert state machine into application
code. The full reasoning is in the README.

---

## 6. Read side

| Endpoint | Source | Notes |
|---|---|---|
| `GET /devices` | `devices` ⟕ open `alerts` | brief's fields + `condition`, `last_seen_ago_s`, `open_alert`; filters and sort |
| `GET /devices/{id}` | same + health query | adds `health`: plain-English findings |
| `GET /devices/{id}/telemetry` | `telemetry (device_id, ts)` index | ISO, `now` or relative times, `last=`; `every=` downsamples with `date_bin` |
| `GET /alerts` | `alerts` | `status`, `device_id` and `limit` filters; `duration_s` |
| `GET /summary` | `devices`, `alerts`, `rejected_messages` | dashboard tiles |
| `GET /stats`, `/devices/{id}/diagnostics` | all tables | counters and raw evidence for triage |

### Health check (`api/app/health.py`)

The README's triage procedure is turned into a pure function that takes a handful of numbers
(offline?, SOC, rejections in the last 10 min, clock-suspect count, latest-vs-last-seen lag,
recent duplicates, how many other buses are offline) and returns findings such as:

* **Offline:** with the likely cause: flat battery, every message being rejected, or nothing
  arriving at all (and whether many other buses are offline too, which points at the network or
  the server).
* **Partial rejections:** with the reasons.
* **Every message looks like a duplicate:** the device probably reset `seq` after a reboot.
* **Readings not updating:** the device clock jumped backwards.
* **Wrong device clock:** readings were stored using server time.
* **Overheating:** duration and peak temperature.

---

## 7. Dashboard

```mermaid
flowchart LR
    subgraph Fleet["Fleet page  /#/"]
        T["Summary tiles"] --> F["filter"]
        M["Live map (Leaflet)"]
        AP["Alerts panel"]
        TB["Fleet table<br/>search, chips, sort"]
        F --> M
        F --> TB
    end
    subgraph Bus["Bus page  /#/bus/{id}"]
        H["Health findings"]
        C["Temp + charge charts (Recharts)<br/>thresholds, alert shading, gaps"]
        R["Route map"]
        D["Readings table + diagnostics"]
    end
    M -- click --> Bus
    TB -- click --> Bus
    AP -- click --> Bus
```

* **Polling, not push.** The fleet page polls every 2 s and the bus page every 3–15 s. Polling
  pauses while the tab is hidden. At 200 buses, `/devices` is about 50 KB and takes about 20 ms.
  Server-sent events would be the next step at a much larger scale.
* **Hash routes** (`/#/bus/bus-017`) so dashboard URLs never collide with API paths like
  `/devices`.
* **Status is never color alone:** every condition has an icon, a label and a color. On the
  map, overheating buses are drawn bigger and offline ones hollow.
* Charts show one measure per axis. The 55/50 thresholds are dashed reference lines, alert
  periods are shaded, gaps in data break the line, and a data table is available for every chart.

---

## 8. Capacity at 200 buses (measured)

| | |
|---|---|
| ingest latency | p50 ≈ 11 ms, p95 ≈ 20–45 ms |
| CPU | API ≈ 45% of one core, Postgres ≈ 35% |
| storage | ≈ 175 bytes/reading → ≈ 3 GB/day |
| headroom | ≈ 2× in a single API process |

### Scaling path

```mermaid
flowchart LR
    A["Today<br/>1 API process<br/>1 Postgres"] --> B["~500 buses<br/>uvicorn --workers N<br/>or replicas behind a load balancer"]
    B --> C["Months of data<br/>daily partitions on telemetry<br/>retention + compression<br/>(pg_partman or TimescaleDB)"]
    C --> D["Thousands of buses<br/>queue in front of ingest<br/>(Kafka / NATS),<br/>consumers partitioned by device_id"]
```

* **More API workers** work without code changes, because all per-bus state and locking live in
  Postgres. The in-process `since_process_start` counters in `/stats` become per worker.
* **Partitioning** requires the dedupe key to include the time column: `(device_id, seq, ts)`.
  That still catches true duplicates, because a resent message carries the same `ts`.
* **A queue** decouples devices from database hiccups. Partitioning consumers by `device_id`
  keeps per-bus ordering, so the row lock could then go away.

---

## 9. Known limitations

| Limitation | Effect | Fix |
|---|---|---|
| `seq` reset on device reboot | New messages are dropped as duplicates (the health check flags it) | Devices send a `boot_id`; dedupe on `(device_id, boot_id, seq)` |
| Late hot readings don't affect alerts | A delayed burst of heat won't open an alert retroactively | Recompute the streak from history when a late reading arrives |
| Offline and alerts are pull-only | Someone has to be looking at the dashboard | Webhook or pager on alert open/close and on online→offline transitions |
| No authentication | Anyone who can reach the API can post data | mTLS or per-device tokens bound to `device_id`; login for the dashboard |
| Map tiles from the public OpenStreetMap servers | Needs internet; fair-use limits | Self-hosted or commercial tile server |

---

## 10. Code map

| Path | Responsibility |
|---|---|
| `api/app/main.py` | HTTP endpoints, query parameters, serves the dashboard |
| `api/app/store.py` | Ingest transaction and all SQL |
| `api/app/validation.py` | Message parsing, validation, clock window |
| `api/app/alerts.py` | Alert rule (pure) |
| `api/app/health.py` | Health findings (pure) |
| `api/app/schema.sql` | Tables, indexes, constraints |
| `api/tests/` | Unit tests for validation, alert rule and health check |
| `web/src/` | React dashboard: `App.tsx`, `components/`, typed client in `api.ts` |
| `simulator/simulator.py` | 200 buses plus the edge-case roles |
| `scripts/smoke_test.py` | End-to-end check of every required case |
