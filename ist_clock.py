"""SA-10: single injectable IST clock for SuTrAna.

Previously 29 call sites used naive ``datetime.now()`` (host-local time,
no tz), which silently shifts session dates / DTE / log paths if the host
is not already on IST. All of those now route through here.

Design:
- Fixed offset UTC+05:30 (India has no DST), matching the IST_OFFSET
  already used in forecast_engine.py / kite_mcp_server.py.
- ``now_ist()`` returns an *aware* datetime. Its ``strftime`` output is
  identical to the old naive local-time formatting on an IST host, so
  formatted strings (dates, timestamps, log paths) do not change.
- Test injection: ``override_now(dt)`` pins the clock; ``clear_override()``
  restores wall time. Tests patch ``ist_clock.now_ist`` (or use the
  override) instead of patching each module's ``datetime`` class.

Stdlib only; no logging / DB / network side effects.
"""
from datetime import datetime, timedelta, timezone
from typing import Optional

IST = timezone(timedelta(hours=5, minutes=30), name="IST")

_override: Optional[datetime] = None


def now_ist() -> datetime:
    """Current time in IST (aware). Returns the pinned override when set."""
    if _override is not None:
        return _override
    return datetime.now(IST)


def override_now(dt: datetime) -> None:
    """Pin the clock to ``dt`` (test injection). Naive ``dt`` is taken as IST wall time.

    Naive pins are stored as-is (not tz-tagged): the 29 converted call sites
    only ``strftime``/``.date()``/``.isoformat()`` the value, and legacy
    comparisons such as ``now_dt - cr_dt`` (naive parsed timestamps) assume
    a naive operand. Tagging would raise TypeError there. Aware ``dt`` is
    stored unchanged. Production (no override) always returns aware IST."""
    global _override
    if dt is None:
        _override = None
        return
    _override = dt


def clear_override() -> None:
    """Restore real wall-clock time."""
    global _override
    _override = None


def today_ist():
    """Today's date in IST."""
    return now_ist().date()


if __name__ == "__main__":  # pragma: no cover - manual smoke
    print(now_ist().strftime("%Y-%m-%d %H:%M:%S %p IST"))
