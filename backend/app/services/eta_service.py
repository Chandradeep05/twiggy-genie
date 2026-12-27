"""Deterministic delivery ETA and IST opening-hours evaluation (DEC-03, DEC-04)."""

from __future__ import annotations

import math
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime, timezone
from typing import Literal, Optional
from zoneinfo import ZoneInfo

EARTH_RADIUS_KM = 6371.0
ROAD_DISTANCE_FACTOR = 1.35
ASSUMED_TRAVEL_SPEED_KMH = 25.0
MIN_TRAVEL_MINUTES = 10
CITY_FALLBACK_TRAVEL_MINUTES = 20

ETABasis = Literal["coordinate_estimate", "city_estimate"]
DEFAULT_TIMEZONE = ZoneInfo("Asia/Kolkata")

# Optional evaluation-only clock override (strictly None in production).
_eval_clock_override_utc: ContextVar[datetime | None] = ContextVar(
    "twiggy_eval_clock_override_utc", default=None
)


@contextmanager
def override_eval_clock(now_utc: datetime) -> Iterator[datetime]:
    """Temporarily override the reference UTC clock for operating-hours evaluation.

    Rejects naive datetimes (missing ``tzinfo`` or ``utcoffset() is None``) so
    callers must supply an explicit timezone. Always restores the prior ContextVar
    value on exit, exception, or cancellation.
    """
    if not isinstance(now_utc, datetime):
        raise TypeError("Evaluation clock override must be a timezone-aware datetime.")
    if now_utc.tzinfo is None or now_utc.utcoffset() is None:
        raise ValueError("Evaluation clock override must be a timezone-aware datetime.")
    normalized = now_utc.astimezone(UTC)
    token = _eval_clock_override_utc.set(normalized)
    try:
        yield normalized
    finally:
        _eval_clock_override_utc.reset(token)


def get_effective_eval_clock_utc() -> datetime | None:
    """Return the active evaluation clock override in UTC, or None in production."""
    return _eval_clock_override_utc.get()


@dataclass(frozen=True)
class ETAResult:
    eta_minutes: int
    prep_minutes: int
    travel_minutes: int
    eta_basis: ETABasis
    distance_km: Optional[float]
    assumptions: str


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute great-circle distance in kilometers between two WGS84 points."""
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return EARTH_RADIUS_KM * c


def _validate_coord(name: str, value: float, low: float, high: float) -> None:
    if not math.isfinite(value) or not (low <= value <= high):
        raise ValueError(f"{name} must be a finite number between {low:g} and {high:g}.")


def calculate_eta(
    prep_minutes: int,
    restaurant_lat: float,
    restaurant_lng: float,
    user_lat: Optional[float] = None,
    user_lng: Optional[float] = None,
) -> ETAResult:
    """Calculate deterministic ETA from prep time + coordinate/city travel estimate.

    Never invents user coordinates or claims an actual courier ETA.
    Raises ValueError for non-finite or out-of-range coordinates.
    """
    _validate_coord("restaurant_lat", restaurant_lat, -90.0, 90.0)
    _validate_coord("restaurant_lng", restaurant_lng, -180.0, 180.0)
    if user_lat is not None:
        _validate_coord("user_lat", user_lat, -90.0, 90.0)
    if user_lng is not None:
        _validate_coord("user_lng", user_lng, -180.0, 180.0)

    if user_lat is not None and user_lng is not None:
        raw_km = haversine_km(user_lat, user_lng, restaurant_lat, restaurant_lng)
        road_km = raw_km * ROAD_DISTANCE_FACTOR
        raw_travel = math.ceil((road_km / ASSUMED_TRAVEL_SPEED_KMH) * 60.0)
        travel = max(MIN_TRAVEL_MINUTES, raw_travel)
        return ETAResult(
            eta_minutes=prep_minutes + travel,
            prep_minutes=prep_minutes,
            travel_minutes=travel,
            eta_basis="coordinate_estimate",
            distance_km=round(raw_km, 2),
            assumptions=(
                f"Haversine x {ROAD_DISTANCE_FACTOR} road factor at "
                f"{ASSUMED_TRAVEL_SPEED_KMH:.0f} km/h, {MIN_TRAVEL_MINUTES}-min floor "
                "(estimate, not a guaranteed courier ETA)."
            ),
        )

    return ETAResult(
        eta_minutes=prep_minutes + CITY_FALLBACK_TRAVEL_MINUTES,
        prep_minutes=prep_minutes,
        travel_minutes=CITY_FALLBACK_TRAVEL_MINUTES,
        eta_basis="city_estimate",
        distance_km=None,
        assumptions=(
            f"City-level fallback: {CITY_FALLBACK_TRAVEL_MINUTES}-min estimated travel "
            "+ prep time (no user coordinates supplied; not a guaranteed courier ETA)."
        ),
    )


def _now_utc() -> datetime:
    return datetime.now(UTC)


def is_restaurant_open_at(
    is_open_flag: bool,
    opens_at_minute: int,
    closes_at_minute: int,
    now_utc: Optional[datetime] = None,
    tz_name: str = "Asia/Kolkata",
) -> bool:
    """Evaluate restaurant openness using both ``is_open`` flag and local schedule.

    - ``is_open_flag == False`` ALWAYS returns False (overrides schedule).
    - Overnight schedules (``closes_at_minute < opens_at_minute``, e.g. 18:00-02:00)
      are open iff ``local_min >= opens_at_minute OR local_min < closes_at_minute``.
    - Same-day schedules (e.g. 10:00-23:00) are open iff
      ``opens_at_minute <= local_min < closes_at_minute``.
    """
    if not is_open_flag:
        return False

    utc_dt = now_utc if now_utc is not None else _eval_clock_override_utc.get()
    if utc_dt is None:
        utc_dt = _now_utc()
    if utc_dt.tzinfo is None:
        utc_dt = utc_dt.replace(tzinfo=timezone.utc)
    tz = DEFAULT_TIMEZONE if tz_name == "Asia/Kolkata" else ZoneInfo(tz_name)
    local_dt = utc_dt.astimezone(tz)
    local_min = local_dt.hour * 60 + local_dt.minute

    if closes_at_minute < opens_at_minute:
        return local_min >= opens_at_minute or local_min < closes_at_minute
    return opens_at_minute <= local_min < closes_at_minute
