import json
from datetime import datetime, timedelta, timezone

import pytest

from app.validation import Rejected, effective_ts, parse_message

GOOD = {"device_id": "bus-017", "seq": 1042, "ts": "2026-12-18T10:00:03.250Z",
        "battery": {"soc": 71.5, "temp_c": 43.2}, "gps": {"lat": 12.9716, "lon": 77.5946}}


def body(**changes):
    d = json.loads(json.dumps(GOOD))
    for k, v in changes.items():
        if v is None:
            d.pop(k)
        else:
            d[k] = v
    return json.dumps(d).encode()


def reason(raw: bytes) -> str:
    with pytest.raises(Rejected) as exc:
        parse_message(raw)
    return exc.value.reason


def test_sample_message_parses():
    m = parse_message(json.dumps(GOOD).encode())
    assert m.device_id == "bus-017" and m.seq == 1042 and m.temp_c == 43.2
    assert m.ts == datetime(2026, 12, 18, 10, 0, 3, 250000, tzinfo=timezone.utc)


@pytest.mark.parametrize("raw,expected", [
    (b'{"device_id": "bus-1", "seq": 1', "malformed_json"),
    (b"", "malformed_json"),
    (b"\xff\xfe", "malformed_json"),
    (b"[1,2]", "not_an_object"),
    (body(battery=None), "missing_battery"),
    (body(battery="hot"), "bad_battery"),
    (body(battery={"soc": 50}), "bad_battery"),
    (body(battery={"soc": "50", "temp_c": 40}), "bad_battery"),
    (body(battery={"soc": 150, "temp_c": 40}), "bad_battery"),
    (body(gps=None), "missing_gps"),
    (body(gps={"lat": 200, "lon": 0}), "bad_gps"),
    (body(device_id=None), "bad_device_id"),
    (body(seq="7"), "bad_seq"),
    (body(seq=True), "bad_seq"),
    (body(ts="yesterday"), "bad_ts"),
    (body(ts="2026-12-18T10:00:03"), "bad_ts"),
    (b'{"device_id":"b","seq":1,"ts":"2026-12-18T10:00:03Z","battery":{"soc":NaN,"temp_c":1},'
     b'"gps":{"lat":1,"lon":1}}', "malformed_json"),
])
def test_rejections(raw, expected):
    assert reason(raw) == expected


def test_rejection_keeps_device_id_when_readable():
    with pytest.raises(Rejected) as exc:
        parse_message(body(battery=None))
    assert exc.value.device_id == "bus-017"


NOW = datetime(2026, 12, 18, 10, 0, 0, tzinfo=timezone.utc)


def test_plausible_ts_is_kept():
    ts = NOW - timedelta(minutes=30)          # e.g. buffered while in a tunnel
    assert effective_ts(ts, NOW) == (ts, False)


@pytest.mark.parametrize("ts", [
    datetime(1970, 1, 1, tzinfo=timezone.utc),
    NOW + timedelta(days=1),
])
def test_implausible_ts_falls_back_to_receive_time(ts):
    assert effective_ts(ts, NOW) == (NOW, True)
