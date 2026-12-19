from app.alerts import evaluate


def run(temps):
    """Feed temperatures through the rule; return list of actions and final open state."""
    streak, smax, is_open, actions, peak = 0, None, False, [], None
    for t in temps:
        d = evaluate(streak, smax, is_open, t)
        streak, smax = d.hot_streak, d.streak_max_temp
        actions.append(d.action)
        if d.action == "open":
            is_open, peak = True, d.max_temp_c
        elif d.action == "update":
            peak = max(peak, d.max_temp_c)
        elif d.action == "close":
            is_open = False
    return actions, is_open, peak


def test_spec_example():
    actions, is_open, peak = run([54, 56, 57, 58, 56, 52, 53, 49])
    assert actions == ["none", "none", "none", "open", "update", "update", "update", "close"]
    assert not is_open
    assert peak == 58


def test_single_hot_reading_is_a_glitch():
    actions, is_open, _ = run([40, 63, 40, 40, 63, 41])
    assert "open" not in actions and not is_open


def test_two_hot_then_cool_resets_streak():
    actions, _, _ = run([56, 57, 54, 56, 57])
    assert "open" not in actions


def test_exactly_55_is_not_above_55():
    actions, _, _ = run([55, 55, 55, 55])
    assert "open" not in actions


def test_exactly_50_does_not_close():
    actions, is_open, _ = run([56, 57, 58, 50])
    assert actions[-1] == "update" and is_open


def test_staying_hot_is_one_alert():
    actions, is_open, peak = run([60] * 3600)
    assert actions.count("open") == 1 and is_open and peak == 60


def test_hovering_around_55_does_not_flap():
    temps = [56, 57, 58] + [54, 56, 53, 57, 55, 51, 56] * 50
    actions, is_open, _ = run(temps)
    assert actions.count("open") == 1 and actions.count("close") == 0 and is_open


def test_reopens_only_after_new_streak():
    actions, _, _ = run([56, 57, 58, 49, 56, 57, 58])
    assert actions.count("open") == 2 and actions[3] == "close" and actions[6] == "open"


def test_peak_counts_whole_streak():
    _, _, peak = run([59, 57, 56])
    assert peak == 59
