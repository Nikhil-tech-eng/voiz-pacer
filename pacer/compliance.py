"""Compliance rules for outbound collections calls."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .config import PacerConfig

IST = ZoneInfo("Asia/Kolkata")


def within_calling_window(now: datetime, cfg: PacerConfig) -> bool:
    """Borrowers may only be called between 08:00 and 19:00."""
    if now.tzinfo is None:
        local_now = now.replace(tzinfo=IST)
    else:
        local_now = now.astimezone(IST)
    local_time = local_now.time().replace(tzinfo=None)
    return cfg.window_start <= local_time < cfg.window_end


def next_calling_window(now: datetime, cfg: PacerConfig) -> datetime:
    """Return the next 08:00 IST start for work that misses the window."""
    if now.tzinfo is None:
        local_now = now.replace(tzinfo=IST)
    else:
        local_now = now.astimezone(IST)

    local_time = local_now.time().replace(tzinfo=None)
    if local_time < cfg.window_start:
        next_day = local_now
    else:
        next_day = local_now + timedelta(days=1)
    return next_day.replace(
        hour=cfg.window_start.hour,
        minute=cfg.window_start.minute,
        second=cfg.window_start.second,
        microsecond=cfg.window_start.microsecond,
        tzinfo=IST,
    )


def attempts_remaining(attempts_today: int, cfg: PacerConfig) -> bool:
    return attempts_today < cfg.max_attempts_per_day
