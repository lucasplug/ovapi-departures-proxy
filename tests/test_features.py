"""Tests for walk time, cancelled trips, multiple stops and empty_reason."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.ovapi import OVAPI_TZ, build_cancelled, build_departures, parse_tpc_stops
from app.poller import DepartureCache
from app.views import build_view, empty_reason

FIXTURES = Path(__file__).parent / "fixtures"
NOW_NL = datetime(2026, 7, 12, 16, 50, 0, tzinfo=OVAPI_TZ)


@pytest.fixture()
def payload() -> dict:
    return json.loads((FIXTURES / "tpc_sample.json").read_text())


def _two_stop_payload(payload: dict) -> dict:
    """Second stop (other direction) with one line-385 trip and one cancellation."""
    other = copy.deepcopy(payload["54460131"])
    other["Stop"]["TimingPointName"] = "Katwijk, Gemeentehuis (overkant)"
    other["Stop"]["TimingPointCode"] = "54460130"
    passes = {}
    for key, journey in other["Passes"].items():
        if journey["TripStopStatus"] in {"PLANNED", "DRIVING"} and "1047" in key:
            passes[key] = dict(journey, TargetDepartureTime="2026-07-12T17:10:00",
                               ExpectedDepartureTime="2026-07-12T17:10:00",
                               DestinationName50="Leiden CS")
        if "1049" in key:
            passes[key] = dict(journey, TripStopStatus="CANCEL", DestinationName50="Leiden CS")
    other["Passes"] = passes
    return {"54460131": payload["54460131"], "54460130": other}


def test_parse_multiple_stops(payload):
    stops = parse_tpc_stops(_two_stop_payload(payload), reference=NOW_NL)
    assert set(stops) == {"54460131", "54460130"}
    name, passes = stops["54460130"]
    assert name == "Katwijk, Gemeentehuis (overkant)"
    assert {p.tpc for p in passes} == {"54460130"}
    assert {p.tpc for p in stops["54460131"][1]} == {"54460131"}


def test_walk_minutes_adds_leave_in_and_reachable(payload):
    _, passes = parse_tpc_stops(payload)["54460131"]
    departures = build_departures(passes, now=NOW_NL, line_filter=("385",), walk_minutes=10)
    assert [d["minutes_until"] for d in departures] == [9, 38, 68]
    assert [d["leave_in_minutes"] for d in departures] == [-1, 28, 58]
    assert [d["reachable"] for d in departures] == [False, True, True]


def test_without_walk_minutes_no_extra_fields(payload):
    _, passes = parse_tpc_stops(payload)["54460131"]
    departures = build_departures(passes, now=NOW_NL)
    assert all("leave_in_minutes" not in d and "reachable" not in d for d in departures)
    assert all(d["stop"] == "54460131" for d in departures)


def test_cancelled_trips_are_listed_separately(payload):
    journey = payload["54460131"]["Passes"]["QBUZZ_20260712_M385_1047_54460131"]
    journey["TripStopStatus"] = "CANCEL"
    _, passes = parse_tpc_stops(payload)["54460131"]

    departures = build_departures(passes, now=NOW_NL, line_filter=("385",))
    assert "2026-07-12T17:28:00+02:00" not in [d["expected"] for d in departures]

    cancelled = build_cancelled(passes, now=NOW_NL, line_filter=("385",))
    assert cancelled == [
        {
            "line": "385",
            "destination": "Den Haag CS",
            "planned": "2026-07-12T17:28:00+02:00",
            "stop": "54460131",
        }
    ]
    assert build_cancelled(passes, now=NOW_NL, line_filter=("31",)) == []
    # Cancellations in the past are not interesting any more.
    assert build_cancelled(passes, now=NOW_NL + timedelta(hours=1)) == []


def _cache(payload: dict) -> DepartureCache:
    stops = parse_tpc_stops(payload, reference=NOW_NL)
    cache = DepartureCache(
        passes=[p for _, ps in stops.values() for p in ps],
        stop_names={tpc: name for tpc, (name, _) in stops.items()},
        updated=NOW_NL,
        has_data=True,
    )
    cache.stop_name = cache.stop_names["54460131"]
    return cache


def test_view_filters_on_stop(payload):
    cache = _cache(_two_stop_payload(payload))

    both = build_view(cache, NOW_NL, line_filter=("385",))
    assert {d["stop"] for d in both["departures"]} == {"54460131", "54460130"}
    assert both["stop_name"] == "Katwijk, Gemeentehuis"

    other = build_view(cache, NOW_NL, stop="54460130")
    assert other["stop"] == "54460130"
    assert other["stop_name"] == "Katwijk, Gemeentehuis (overkant)"
    assert [d["destination"] for d in other["departures"]] == ["Leiden CS"]
    assert other["departures"][0]["stop_name"] == "Katwijk, Gemeentehuis (overkant)"
    assert [c["planned"] for c in other["cancelled"]] == ["2026-07-12T17:58:00+02:00"]
    assert other["empty_reason"] is None


def test_empty_reason_values(payload):
    assert empty_reason(DepartureCache(), []) == "no_data"

    stale = _cache(payload)
    stale.consecutive_failures = 2
    assert empty_reason(stale, []) == "stale"

    fresh = _cache(payload)
    assert empty_reason(fresh, []) == "no_upcoming_departures"
    assert empty_reason(fresh, [{"line": "385"}]) is None

    late = build_view(fresh, NOW_NL + timedelta(hours=3))
    assert late["departures"] == []
    assert late["empty_reason"] == "no_upcoming_departures"
