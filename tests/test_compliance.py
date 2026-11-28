from datetime import datetime, timedelta

from pacer.clock import IST
from pacer.compliance import attempts_remaining, next_calling_window, within_calling_window
from pacer.config import PacerConfig

cfg = PacerConfig()


def at(h, m=0):
    return datetime(2026, 11, 24, h, m, tzinfo=IST)


def test_mid_morning_is_callable():
    assert within_calling_window(at(10, 30), cfg)


def test_late_night_is_blocked():
    assert not within_calling_window(at(22, 0), cfg)


def test_early_morning_is_blocked():
    assert not within_calling_window(at(7, 0), cfg)


def test_calling_window_has_exact_start_and_end_boundaries():
    assert within_calling_window(datetime(2026, 11, 24, 8, 0, 0, tzinfo=IST), cfg)
    assert not within_calling_window(datetime(2026, 11, 24, 7, 59, 59, tzinfo=IST), cfg)
    assert within_calling_window(datetime(2026, 11, 24, 18, 59, 59, tzinfo=IST), cfg)
    assert not within_calling_window(datetime(2026, 11, 24, 19, 0, 0, tzinfo=IST), cfg)


def test_next_calling_window_after_evening():
    next_start = next_calling_window(at(19, 0), cfg)
    assert next_start.date() == datetime(2026, 11, 24, tzinfo=IST).date() + timedelta(days=1)
    assert (next_start.hour, next_start.minute) == (8, 0)


def test_attempt_cap():
    assert attempts_remaining(2, cfg)
    assert not attempts_remaining(3, cfg)
