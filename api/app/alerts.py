"""Overheat alert rule, as a pure function so it can be tested without a database.

Rule:
  * open when battery.temp_c is above 55 for 3 readings in a row
  * close when battery.temp_c drops below 50
  * at most one open alert per bus
"""
from dataclasses import dataclass
from typing import Literal, Optional

OPEN_ABOVE_C = 55.0
CLOSE_BELOW_C = 50.0
READINGS_TO_OPEN = 3

Action = Literal["open", "close", "update", "none"]


@dataclass(frozen=True)
class Decision:
    hot_streak: int                 # new count of consecutive readings above OPEN_ABOVE_C
    streak_max_temp: Optional[float]
    action: Action                  # what to do with the alert table
    max_temp_c: Optional[float]     # temperature to record for "open"/"update"


def evaluate(hot_streak: int, streak_max_temp: Optional[float],
             has_open_alert: bool, temp_c: float) -> Decision:
    if temp_c > OPEN_ABOVE_C:
        hot_streak += 1
        streak_max_temp = temp_c if streak_max_temp is None else max(streak_max_temp, temp_c)
    else:
        hot_streak = 0
        streak_max_temp = None

    if has_open_alert:
        if temp_c < CLOSE_BELOW_C:
            return Decision(hot_streak, streak_max_temp, "close", None)
        # Still open (anything >= 50 keeps it open): just track the peak.
        return Decision(hot_streak, streak_max_temp, "update", temp_c)

    if hot_streak >= READINGS_TO_OPEN:
        return Decision(hot_streak, streak_max_temp, "open", streak_max_temp)

    return Decision(hot_streak, streak_max_temp, "none", None)
