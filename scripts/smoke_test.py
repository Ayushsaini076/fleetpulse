#!/usr/bin/env python3
"""End-to-end check of every required case against a running API (stdlib only).

    python3 scripts/smoke_test.py [http://localhost:8000]

Uses a fresh device id per run, so it does not interfere with the simulator.
"""
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
DEV = f"smoke-{int(time.time())}"
T0 = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(minutes=10)


def iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


def call(method, path, body=None):
    data = body if isinstance(body, bytes) else (json.dumps(body).encode() if body is not None else None)
    req = urllib.request.Request(BASE + path, data=data, method=method,
                                 headers={"content-type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def msg(seq, temp, ts=None):
    return {"device_id": DEV, "seq": seq, "ts": iso(ts or T0 + timedelta(seconds=seq)),
            "battery": {"soc": 80.0, "temp_c": temp}, "gps": {"lat": 12.97, "lon": 77.59 + seq / 1e4}}


def check(cond, what):
    print(("PASS " if cond else "FAIL ") + what)
    if not cond:
        check.failed = True


check.failed = False

# 1. spec alert example: 54,56,57,58 opens at 58; 56,52,53 keep open; 49 closes
for seq, t in enumerate([54, 56, 57, 58], start=1):
    call("POST", "/ingest", msg(seq, t))
_, open_alerts = call("GET", "/alerts?status=open")
mine = [a for a in open_alerts if a["device_id"] == DEV]
check(len(mine) == 1 and mine[0]["opened_at"] == iso(T0 + timedelta(seconds=4)).replace("Z", ".000Z"),
      "alert opens on the 3rd consecutive reading above 55 (the 58)")
for seq, t in enumerate([56, 52, 53], start=5):
    call("POST", "/ingest", msg(seq, t))
_, open_alerts = call("GET", "/alerts?status=open")
check(sum(a["device_id"] == DEV for a in open_alerts) == 1, "56, 52, 53 keep the same alert open")
call("POST", "/ingest", msg(8, 49))
_, closed = call("GET", "/alerts?status=closed")
mine = [a for a in closed if a["device_id"] == DEV]
check(len(mine) == 1 and mine[0]["max_temp_c"] == 58 and mine[0]["closed_at"],
      "49 closes it; max_temp_c == 58")
_, all_alerts = call("GET", "/alerts")
check(sum(a["device_id"] == DEV for a in all_alerts) == 1, "unfiltered /alerts includes it")

# 2. duplicate
s1, r1 = call("POST", "/ingest", msg(9, 40))
s2, r2 = call("POST", "/ingest", msg(9, 40))
check(r1["result"] == "stored" and r2["result"] == "duplicate", "same device_id+seq stored once")

# 3. out of order: seq 11 arrives, then seq 10 (older ts)
call("POST", "/ingest", msg(11, 41))
_, r = call("POST", "/ingest", msg(10, 40))
check(r.get("out_of_order") is True, "late message is stored (flagged out_of_order)")
_, devs = call("GET", "/devices")
me = next(d for d in devs if d["device_id"] == DEV)
check(me["battery"]["temp_c"] == 41 and me["status"] == "online",
      "latest state uses the newest ts, not the last arrival")

# 4. bad clocks
_, r70 = call("POST", "/ingest", msg(12, 40, ts=datetime(1970, 1, 1, tzinfo=timezone.utc)))
_, rfut = call("POST", "/ingest", msg(13, 40, ts=datetime.now(timezone.utc) + timedelta(days=1)))
check(r70.get("clock_suspect") and rfut.get("clock_suspect"), "1970 / +1 day ts stored and flagged")

# 5. malformed / missing battery
s_bad, rb = call("POST", "/ingest", b'{"device_id": "' + DEV.encode() + b'", "seq": 14, "ts"')
nob = msg(15, 40)
nob.pop("battery")
s_nob, rn = call("POST", "/ingest", nob)
check(s_bad == 400 and rb["error"] == "malformed_json", "malformed JSON rejected (400)")
check(s_nob == 400 and rn["error"] == "missing_battery", "missing battery rejected (400)")
status, health = call("GET", "/healthz")
check(status == 200, "service still healthy")

# history contains everything stored, in ts order
frm, to = iso(T0 - timedelta(hours=1)), iso(datetime.now(timezone.utc) + timedelta(days=2))
_, hist = call("GET", f"/devices/{DEV}/telemetry?from={frm}&to={to}")
seqs = [h["seq"] for h in hist]
check(sorted(seqs) == list(range(1, 14)) and seqs.index(10) < seqs.index(11),
      f"history has seqs 1..13 once each, ordered by ts (got {seqs})")
s404, _ = call("GET", "/devices/nope/telemetry")
check(s404 == 404, "unknown device -> 404")

_, diag = call("GET", f"/devices/{DEV}/diagnostics")
check(diag["counters"] == {"stored": 13, "duplicates": 1, "out_of_order": 1, "clock_suspect": 2}
      and diag["rejections_by_reason"].get("missing_battery") == 1,
      f"diagnostics counters {diag['counters']} {diag['rejections_by_reason']}")

print("\nALL PASSED" if not check.failed else "\nSOME CHECKS FAILED")
sys.exit(1 if check.failed else 0)
