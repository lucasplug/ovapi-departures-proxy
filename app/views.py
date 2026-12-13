"""Builds the departures payload shared by the HTTP API and MQTT push."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from .ovapi import build_cancelled, build_departures
from .poller import DepartureCache


def empty_reason(cache: DepartureCache, departures: list[dict[str, Any]]) -> str | None:
    """Why ``departures`` is empty, or None when it is not.

    - ``no_data``: OVapi has not answered successfully yet;
    - ``stale``: OVapi is currently failing, the cached data may be outdated;
    - ``no_upcoming_departures``: OVapi answered but lists nothing upcoming.
      OVapi only looks roughly 1-1.5 hours ahead, so this does not reliably
      mean that there is no more service today.
    """
    if departures:
        return None
    if not cache.has_data:
        return "no_data"
    if cache.stale:
        return "stale"
    return "no_upcoming_departures"


def build_view(
    cache: DepartureCache,
    now: datetime,
    *,
    stop: str | None = None,
    line_filter: tuple[str, ...] = (),
    limit: int = 0,
    walk_minutes: int = 0,
) -> dict[str, Any]:
    """Departures (optionally of one stop) plus the cache status fields."""
    passes = cache.passes
    stop_name = cache.stop_name
    if stop is not None:
        passes = [p for p in passes if p.tpc == stop]
        stop_name = cache.stop_names.get(stop)

    departures = build_departures(
        passes,
        now=now,
        line_filter=line_filter,
        limit=limit,
        walk_minutes=walk_minutes,
        stop_names=cache.stop_names,
    )
    view: dict[str, Any] = {
        "stop_name": stop_name,
        "updated": cache.updated.isoformat() if cache.updated else None,
        "age_seconds": cache.age_seconds(),
        "stale": cache.stale,
        "departures": departures,
        "cancelled": build_cancelled(passes, now=now, line_filter=line_filter),
        "empty_reason": empty_reason(cache, departures),
    }
    if stop is not None:
        view["stop"] = stop
    if walk_minutes:
        view["walk_minutes"] = walk_minutes
    return view
