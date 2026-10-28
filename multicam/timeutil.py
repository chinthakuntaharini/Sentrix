"""
Timestamp helpers.

Everything is stored as UTC ISO-8601 with millisecond precision and a fixed
"+00:00" suffix, so stored strings sort chronologically. Conversion to the
configured local timezone happens only at display time.
"""

from datetime import datetime, timezone, tzinfo
from typing import Optional, Union


def utc_iso(epoch_seconds: Optional[float] = None) -> str:
    """UTC ISO string for an epoch timestamp (now if omitted)."""
    if epoch_seconds is None:
        dt = datetime.now(timezone.utc)
    else:
        dt = datetime.fromtimestamp(float(epoch_seconds), tz=timezone.utc)
    return dt.isoformat(timespec="milliseconds")


def parse_iso(value: Union[str, datetime, None]) -> Optional[datetime]:
    """Parse an ISO timestamp into an aware UTC datetime. Naive input is taken as UTC."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def to_epoch(value: Union[str, datetime, None]) -> float:
    dt = parse_iso(value)
    return dt.timestamp() if dt else 0.0


def resolve_timezone(tz_name: str = "") -> Optional[tzinfo]:
    """Return a tzinfo for an IANA name, or None to mean 'system local time'."""
    if not tz_name:
        return None
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(tz_name)
    except Exception:
        # Unknown name or no tz database (Windows without the tzdata package).
        return None


def to_local(value: Union[str, datetime, None], tz_name: str = "") -> Optional[datetime]:
    dt = parse_iso(value)
    if dt is None:
        return None
    return dt.astimezone(resolve_timezone(tz_name))


def format_local(value: Union[str, datetime, None], tz_name: str = "",
                 fmt: str = "%Y-%m-%d %H:%M:%S") -> str:
    dt = to_local(value, tz_name)
    return dt.strftime(fmt) if dt else ""


def local_to_utc_iso(dt: datetime, tz_name: str = "") -> str:
    """Interpret a naive datetime in the display timezone and return UTC ISO."""
    if dt.tzinfo is None:
        tz = resolve_timezone(tz_name)
        dt = dt.replace(tzinfo=tz) if tz else dt.astimezone()
    return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds")
