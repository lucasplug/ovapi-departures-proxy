"""MQTT payload and Home Assistant Discovery tests (no broker needed)."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from app.config import MqttSettings, Settings
from app.mqtt import build_state, discovery_messages, state_topic
from app.ovapi import OVAPI_TZ, parse_tpc_stops
from app.poller import DepartureCache

FIXTURES = Path(__file__).parent / "fixtures"
NOW_NL = datetime(2026, 7, 12, 16, 50, 0, tzinfo=OVAPI_TZ)


def _settings(**mqtt) -> Settings:
    return Settings(
        tpc="54460131,54460130",
        poll_interval_seconds=180,
        user_agent="test",
        port=8000,
        line_filter=("385",),
        limit=0,
        base_url="http://127.0.0.1:9",
        walk_minutes=5,
        mqtt=MqttSettings(host="broker", **mqtt),
    )


def _cache() -> DepartureCache:
    payload = json.loads((FIXTURES / "tpc_sample.json").read_text())
    stops = parse_tpc_stops(payload, reference=NOW_NL)
    return DepartureCache(
        passes=[p for _, ps in stops.values() for p in ps],
        stop_names={tpc: name for tpc, (name, _) in stops.items()},
        updated=NOW_NL,
        has_data=True,
    )


def test_state_payload_per_stop():
    settings = _settings()
    state = build_state(settings, _cache(), "54460131", NOW_NL)
    assert state_topic(settings.mqtt, "54460131") == "ovapi/54460131/state"
    assert state["stop_name"] == "Katwijk, Gemeentehuis"
    assert state["next"] == state["departures"][0]
    assert state["next"]["minutes_until"] == 9
    assert state["next"]["leave_in_minutes"] == 4
    assert state["empty_reason"] is None

    # The second stop had no data in this response.
    empty = build_state(settings, _cache(), "54460130", NOW_NL)
    assert empty["next"] is None
    assert empty["empty_reason"] == "no_upcoming_departures"
    json.dumps(state)  # must be serializable


def test_discovery_messages():
    messages = dict(discovery_messages(_settings(topic_base="bus"), _cache()))
    assert len(messages) == 8  # 4 sensors x 2 stops
    config = messages["homeassistant/sensor/ovapi_54460131_next_departure/config"]
    assert config["device_class"] == "timestamp"
    assert config["state_topic"] == "bus/54460131/state"
    assert config["availability_topic"] == "bus/status"
    assert config["device"]["name"] == "OV Katwijk, Gemeentehuis"
    assert "json_attributes_topic" not in config
    minutes = messages["homeassistant/sensor/ovapi_54460131_minutes_until/config"]
    assert minutes["unit_of_measurement"] == "min"
    assert minutes["json_attributes_topic"] == "bus/54460131/state"
    # Unknown stop name falls back to the TPC.
    other = messages["homeassistant/sensor/ovapi_54460130_next_line/config"]
    assert other["device"]["name"] == "OV Halte 54460130"
