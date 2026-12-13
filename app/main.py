"""FastAPI app: serves the cached OVapi departures to Home Assistant."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from contextlib import asynccontextmanager
from datetime import datetime

import httpx
from fastapi import FastAPI, HTTPException, Query, Request, Response

from .config import MAX_WALK_MINUTES, load_settings
from .ovapi import OVAPI_TZ
from .poller import REQUEST_TIMEOUT_SECONDS, DepartureCache, poll_loop
from .views import build_view

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = load_settings()
    cache = DepartureCache()
    app.state.settings = settings
    app.state.cache = cache

    client = httpx.AsyncClient(
        headers={"User-Agent": settings.user_agent},
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    tasks = [asyncio.create_task(poll_loop(client, settings, cache))]
    publisher = None
    if settings.mqtt is not None:
        # Imported lazily so the HTTP-only setup does not depend on paho.
        from .mqtt import MqttPublisher, publish_loop

        publisher = MqttPublisher(settings)
        tasks.append(asyncio.create_task(publish_loop(publisher, settings, cache)))
    try:
        yield
    finally:
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if publisher is not None:
            publisher.close()
        await client.aclose()


app = FastAPI(
    title="ovapi-departures-proxy",
    description="Caching proxy for OVapi real-time departures (unofficial).",
    lifespan=lifespan,
)


@app.get("/departures")
async def departures(
    request: Request,
    line: str | None = Query(default=None, description="Override LINE_FILTER, comma-separated"),
    limit: int | None = Query(default=None, ge=1, le=50, description="Override LIMIT"),
    stop: str | None = Query(default=None, description="Only this TPC (when OVAPI_TPC lists several)"),
    walk: int | None = Query(
        default=None, ge=0, le=MAX_WALK_MINUTES, description="Override WALK_MINUTES"
    ),
) -> dict:
    settings = request.app.state.settings
    cache: DepartureCache = request.app.state.cache

    if stop is not None and stop not in settings.stops:
        raise HTTPException(status_code=404, detail=f"Unknown stop {stop!r}; see /stops")

    if line is not None:
        line_filter = tuple(part.strip() for part in line.split(",") if part.strip())
    else:
        line_filter = settings.line_filter
    effective_limit = limit if limit is not None else settings.limit

    return build_view(
        cache,
        datetime.now(OVAPI_TZ),
        stop=stop,
        line_filter=line_filter,
        limit=effective_limit,
        walk_minutes=walk if walk is not None else settings.walk_minutes,
    )


@app.get("/stops")
async def stops(request: Request) -> dict:
    """The configured stops (OVAPI_TPC) with their names once known."""
    settings = request.app.state.settings
    cache: DepartureCache = request.app.state.cache
    return {
        "stops": [
            {"tpc": tpc, "stop_name": cache.stop_names.get(tpc)} for tpc in settings.stops
        ]
    }


@app.get("/health")
async def health(request: Request) -> dict:
    cache: DepartureCache = request.app.state.cache
    # Always 200 while the web server runs: an OVapi outage should surface as
    # "degraded"/stale data, not as a container restart loop.
    return {
        "status": "ok" if not cache.stale else "degraded",
        "last_update": cache.updated.isoformat() if cache.updated else None,
        "age_seconds": cache.age_seconds(),
        "consecutive_failures": cache.consecutive_failures,
        "last_error": cache.last_error,
    }


@app.get("/ready")
async def ready(request: Request, response: Response) -> dict:
    """Report whether at least one OVapi response has been cached successfully."""
    cache: DepartureCache = request.app.state.cache
    if not cache.has_data:
        response.status_code = 503
    return {
        "status": "ready" if cache.has_data else "not_ready",
        "last_update": cache.updated.isoformat() if cache.updated else None,
        "age_seconds": cache.age_seconds(),
        "stale": cache.stale,
        "last_error": cache.last_error,
    }
