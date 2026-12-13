"""Parsing of OVapi /tpc/<TPC> responses into departure records.

All functions here are pure (no I/O) so they can be unit-tested against a
recorded fixture. OVapi returns local Dutch wall-clock times *without* a UTC
offset; they are parsed explicitly as Europe/Amsterdam so the service also
works when the container clock runs in UTC.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

OVAPI_TZ = ZoneInfo("Europe/Amsterdam")
UTC = timezone.utc

# Passes in these states are gone or not coming; never show them as a
# departure. Cancelled trips are reported separately (see build_cancelled).
_CANCELLED_STATUSES = frozenset({"CANCEL", "CANCELLED"})
_SKIPPED_STATUSES = frozenset({"PASSED"}) | _CANCELLED_STATUSES
_AMBIGUOUS_TIME_GRACE_SECONDS = 15 * 60


@dataclass(frozen=True)
class Pass:
    """One upcoming vehicle pass at the stop, as reported by OVapi."""

    line: str
    destination: str
    transport_type: str
    planned: datetime
    expected: datetime
    status: str
    # TimingPointCode of the stop this pass belongs to (several stops can be
    # polled in one request).
    tpc: str = ""


def _as_utc(value: datetime) -> datetime:
    """Normalize an aware datetime before comparing or subtracting it."""
    return value.astimezone(UTC)


def parse_ovapi_time(
    value: str,
    *,
    reference: datetime | None = None,
    prefer_future: bool | None = None,
) -> datetime:
    """Parse an OVapi timestamp.

    OVapi sends naive local times like ``2026-07-12T16:58:00``; those are
    interpreted as Europe/Amsterdam. During the repeated hour when daylight
    saving time ends, ``LastUpdateTimeStamp`` is used as a reference to select
    the correct fold. Timestamps that carry an offset are kept as-is.
    """
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is not None:
        return dt

    early = dt.replace(tzinfo=OVAPI_TZ, fold=0)
    late = dt.replace(tzinfo=OVAPI_TZ, fold=1)
    if early.utcoffset() == late.utcoffset() or reference is None:
        return early

    candidates = (early, late)
    reference_utc = _as_utc(reference)
    matching_offset = next(
        (candidate for candidate in candidates if candidate.utcoffset() == reference.utcoffset()),
        None,
    )
    selected = matching_offset or min(
        candidates,
        key=lambda candidate: abs((_as_utc(candidate) - reference_utc).total_seconds()),
    )
    alternative = late if selected is early else early
    selected_delta = (_as_utc(selected) - reference_utc).total_seconds()
    alternative_delta = (_as_utc(alternative) - reference_utc).total_seconds()

    # A journey may be updated a few minutes after its expected departure, so
    # only cross to the other fold when the direction mismatch is substantial.
    if (
        prefer_future is True
        and selected_delta < -_AMBIGUOUS_TIME_GRACE_SECONDS
        and alternative_delta >= 0
    ):
        return alternative
    if (
        prefer_future is False
        and selected_delta > _AMBIGUOUS_TIME_GRACE_SECONDS
        and alternative_delta <= 0
    ):
        return alternative
    return selected


def _is_stop_entry(value: Any) -> bool:
    return isinstance(value, dict) and ("Passes" in value or "Stop" in value)


def _parse_stop_entry(
    tpc: str, stop_entry: dict[str, Any], reference: datetime | None
) -> tuple[str | None, list[Pass]]:
    stop = stop_entry.get("Stop") or {}
    stop_name = stop.get("TimingPointName")

    passes: list[Pass] = []
    for journey in (stop_entry.get("Passes") or {}).values():
        if not isinstance(journey, dict):
            continue
        planned_raw = journey.get("TargetDepartureTime")
        expected_raw = journey.get("ExpectedDepartureTime") or planned_raw
        if not expected_raw:
            continue
        status = str(journey.get("TripStopStatus", "")).upper()
        last_update_raw = journey.get("LastUpdateTimeStamp")
        last_update = (
            parse_ovapi_time(last_update_raw, reference=reference)
            if last_update_raw
            else reference
        )
        expected = parse_ovapi_time(
            expected_raw,
            reference=last_update,
            prefer_future=status not in _SKIPPED_STATUSES,
        )
        passes.append(
            Pass(
                line=str(journey.get("LinePublicNumber", "")),
                destination=str(journey.get("DestinationName50", "")),
                transport_type=str(journey.get("TransportType", "")),
                planned=parse_ovapi_time(planned_raw or expected_raw, reference=expected),
                expected=expected,
                status=status,
                tpc=tpc,
            )
        )
    return stop_name, passes


def parse_tpc_stops(
    payload: dict[str, Any],
    *,
    reference: datetime | None = None,
) -> dict[str, tuple[str | None, list[Pass]]]:
    """Parse a /tpc/<TPC>[,<TPC>...] response into {tpc: (stop_name, passes)}.

    ``reference`` is the poll time and disambiguates naive timestamps during
    the repeated DST hour when a journey has no usable ``LastUpdateTimeStamp``.
    """
    stops = {
        str(tpc): _parse_stop_entry(str(tpc), entry, reference)
        for tpc, entry in payload.items()
        if _is_stop_entry(entry)
    }
    if not stops:
        raise ValueError("Unrecognized OVapi response: no TPC entry with Stop/Passes")
    return stops


def parse_tpc_response(
    payload: dict[str, Any],
    *,
    reference: datetime | None = None,
) -> tuple[str | None, list[Pass]]:
    """Extract the stop name and all passes of the first stop in a response.

    The top-level key is the (dynamic) TimingPointCode, so the stop entry is
    located by shape rather than by key."""
    return next(iter(parse_tpc_stops(payload, reference=reference).values()))


def build_departures(
    passes: list[Pass],
    now: datetime,
    line_filter: tuple[str, ...] = (),
    limit: int = 0,
    walk_minutes: int = 0,
    stop_names: dict[str, str | None] | None = None,
) -> list[dict[str, Any]]:
    """Filter, sort and shape passes into the /departures JSON records.

    Departures whose expected time is in the past (already left) are dropped,
    as are cancelled/passed trips. ``minutes_until`` is computed against
    ``now`` at request time, so it stays fresh between OVapi polls.

    With ``walk_minutes`` each record also gets ``leave_in_minutes`` (when to
    leave home to catch it) and ``reachable`` (whether that is still possible).
    """
    departures: list[dict[str, Any]] = []
    now_utc = _as_utc(now)
    for p in sorted(passes, key=lambda item: _as_utc(item.expected)):
        if p.status in _SKIPPED_STATUSES:
            continue
        expected_utc = _as_utc(p.expected)
        if expected_utc < now_utc:
            continue
        if line_filter and p.line not in line_filter:
            continue
        delay_minutes = round((expected_utc - _as_utc(p.planned)).total_seconds() / 60)
        minutes_until = int((expected_utc - now_utc).total_seconds() // 60)
        record = {
            "line": p.line,
            "destination": p.destination,
            "transport_type": p.transport_type,
            "planned": p.planned.isoformat(),
            "expected": p.expected.isoformat(),
            "delay_minutes": delay_minutes,
            "minutes_until": minutes_until,
            "stop": p.tpc,
            "stop_name": (stop_names or {}).get(p.tpc),
        }
        if walk_minutes:
            record["leave_in_minutes"] = minutes_until - walk_minutes
            record["reachable"] = minutes_until >= walk_minutes
        departures.append(record)
        if limit and len(departures) >= limit:
            break
    return departures


def build_cancelled(
    passes: list[Pass],
    now: datetime,
    line_filter: tuple[str, ...] = (),
) -> list[dict[str, Any]]:
    """Upcoming trips that OVapi reports as cancelled, by planned time.

    Kept out of the departures list so templates that read departures[0]
    keep showing the next bus that actually runs."""
    now_utc = _as_utc(now)
    cancelled: list[dict[str, Any]] = []
    for p in sorted(passes, key=lambda item: _as_utc(item.planned)):
        if p.status not in _CANCELLED_STATUSES:
            continue
        if _as_utc(p.planned) < now_utc:
            continue
        if line_filter and p.line not in line_filter:
            continue
        cancelled.append(
            {
                "line": p.line,
                "destination": p.destination,
                "planned": p.planned.isoformat(),
                "stop": p.tpc,
            }
        )
    return cancelled
