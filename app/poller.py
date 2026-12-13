"""Background poller that fetches OVapi periodically and keeps an in-memory cache.

Fair use: OVapi is a semi-private, non-commercial project. The poll interval
is clamped to at least 60 seconds (see config) and every request carries an
identifying User-Agent. On errors the last good data is kept and served with
``stale: true`` instead of failing. While OVapi keeps failing, the interval
backs off exponentially (capped at MAX_BACKOFF_SECONDS) and only the first
failure is logged with a traceback.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone

import httpx

from .config import Settings
from .ovapi import OVAPI_TZ, Pass, parse_tpc_stops

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 15
MAX_BACKOFF_SECONDS = 900
# Before the first successful poll (e.g. right after a redeploy, when the
# container network may not be up yet) retry quickly a few times, so /ready
# and the Docker healthcheck do not report unhealthy for a full interval.
STARTUP_RETRY_SECONDS = 15
STARTUP_RETRY_ATTEMPTS = 8


@dataclass
class DepartureCache:
    """Last successfully fetched & parsed OVapi data."""

    # Name of the first configured stop (backwards compatible single-stop view).
    stop_name: str | None = None
    # Passes of all configured stops; Pass.tpc says which stop each belongs to.
    passes: list[Pass] = field(default_factory=list)
    stop_names: dict[str, str | None] = field(default_factory=dict)
    updated: datetime | None = None
    consecutive_failures: int = 0
    has_data: bool = False
    last_error: str | None = None

    @property
    def stale(self) -> bool:
        return self.consecutive_failures > 0 or not self.has_data

    def age_seconds(self, now: datetime | None = None) -> int | None:
        """Seconds since the last successful OVapi fetch, or None if never."""
        if self.updated is None:
            return None
        now = now or datetime.now(timezone.utc)
        elapsed = now.astimezone(timezone.utc) - self.updated.astimezone(timezone.utc)
        return max(0, int(elapsed.total_seconds()))


async def poll_once(client: httpx.AsyncClient, settings: Settings, cache: DepartureCache) -> None:
    """Fetch the TPC endpoint once and update the cache (never raises)."""
    url = f"{settings.base_url}/tpc/{settings.tpc}"
    try:
        response = await client.get(url)
        response.raise_for_status()
        fetched_at = datetime.now(OVAPI_TZ)
        stops = parse_tpc_stops(response.json(), reference=fetched_at)
    except Exception as exc:
        cache.consecutive_failures += 1
        cache.last_error = f"{type(exc).__name__}: {exc}"
        if cache.consecutive_failures == 1:
            logger.exception("OVapi poll failed; serving cached data as stale")
        else:
            logger.warning(
                "OVapi poll failed (attempt %d): %s",
                cache.consecutive_failures,
                cache.last_error,
            )
        return

    if cache.consecutive_failures:
        logger.info("OVapi reachable again after %d failed polls", cache.consecutive_failures)

    configured = settings.stops
    missing = [tpc for tpc in configured if tpc not in stops]
    if missing:
        logger.warning("OVapi returned no data for TPC %s", ",".join(missing))

    passes = [p for _, stop_passes in stops.values() for p in stop_passes]
    for tpc, (name, _) in stops.items():
        if name or tpc not in cache.stop_names:
            cache.stop_names[tpc] = name
    first = configured[0] if configured else next(iter(stops))
    cache.stop_name = cache.stop_names.get(first) or cache.stop_name
    cache.passes = passes
    cache.updated = fetched_at
    cache.consecutive_failures = 0
    cache.has_data = True
    cache.last_error = None
    logger.info(
        "OVapi poll ok: %d passes at %s",
        len(passes),
        ", ".join(name or tpc for tpc, name in cache.stop_names.items()),
    )


def next_delay(settings: Settings, consecutive_failures: int, has_data: bool = True) -> int:
    """Seconds until the next poll: the configured interval, doubled per
    consecutive failure so an OVapi outage is not hammered (fair use)."""
    if not has_data and consecutive_failures > 0:
        if consecutive_failures <= STARTUP_RETRY_ATTEMPTS:
            return min(STARTUP_RETRY_SECONDS, settings.poll_interval_seconds)
        # Then continue with the normal backoff, starting at the interval.
        consecutive_failures -= STARTUP_RETRY_ATTEMPTS
    if consecutive_failures <= 0:
        return settings.poll_interval_seconds
    backoff = settings.poll_interval_seconds * 2 ** min(consecutive_failures - 1, 10)
    return max(settings.poll_interval_seconds, min(backoff, MAX_BACKOFF_SECONDS))


async def poll_loop(client: httpx.AsyncClient, settings: Settings, cache: DepartureCache) -> None:
    logger.info(
        "Starting OVapi poller: tpc=%s interval=%ds line_filter=%s",
        settings.tpc,
        settings.poll_interval_seconds,
        ",".join(settings.line_filter) or "<none>",
    )
    while True:
        await poll_once(client, settings, cache)
        await asyncio.sleep(next_delay(settings, cache.consecutive_failures, cache.has_data))
