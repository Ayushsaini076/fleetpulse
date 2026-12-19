from app.health import HealthInputs, assess


def base(**kw):
    d = dict(offline=False, seconds_since_last_seen=1, soc=70.0, temp_c=40.0, lat=12.97, lon=77.59,
             stored_10m=600)
    d.update(kw)
    return HealthInputs(**d)


def titles(h):
    return [(f["level"], f["title"]) for f in assess(h)]


def test_healthy():
    assert titles(base()) == [("good", "Healthy")]


def test_overheating():
    f = assess(base(temp_c=57.0, open_alert_minutes=6, open_alert_max_temp=58.1))
    assert f[0]["level"] == "critical" and "58.1" in f[0]["detail"]


def test_offline_flat_battery():
    f = assess(base(offline=True, seconds_since_last_seen=720, soc=4.0, stored_10m=0))
    assert f[0]["title"] == "Offline for 12 min" and "ran flat" in f[0]["detail"]


def test_offline_but_messages_rejected():
    f = assess(base(offline=True, seconds_since_last_seen=400, stored_10m=0,
                    rejected_10m={"missing_battery": 600}))
    assert "missing_battery (600)" in f[0]["detail"] and "firmware" in f[0]["detail"]


def test_offline_nothing_arriving_mentions_fleet():
    f = assess(base(offline=True, seconds_since_last_seen=400, stored_10m=0, other_offline=12))
    assert "power, modem" in f[0]["detail"] and "12 other buses" in f[0]["detail"]


def test_partial_rejections_is_warning():
    f = assess(base(stored_10m=570, rejected_10m={"malformed_json": 30}))
    assert f[0]["level"] == "warning" and f[0]["title"].startswith("5%")


def test_seq_reset_looks_like_all_duplicates():
    assert ("serious", "Every message looks like a duplicate") in titles(
        base(stored_10m=0, duplicate_recent=True, duplicates_total=500))


def test_clock_backwards():
    assert ("serious", "Readings not updating") in titles(base(latest_lag_s=3600))


def test_clock_suspect_and_duplicates_are_reported_but_not_alarming():
    t = titles(base(clock_suspect_10m=30, duplicate_recent=True, duplicates_total=60))
    assert t == [("warning", "Device clock is wrong"), ("info", "Some messages arrive twice")]
