"""Tests for environment-variable validation in app.config."""

from __future__ import annotations

import pytest

from app.config import (
    MAX_POLL_INTERVAL_SECONDS,
    MIN_POLL_INTERVAL_SECONDS,
    load_settings,
)


@pytest.fixture(autouse=True)
def base_env(monkeypatch):
    monkeypatch.setenv("OVAPI_TPC", "54460130")
    for name in (
        "POLL_INTERVAL_SECONDS", "PORT", "OVAPI_BASE_URL", "LIMIT", "WALK_MINUTES",
        "MQTT_HOST", "MQTT_PORT", "MQTT_TOPIC_BASE", "MQTT_PUBLISH_INTERVAL_SECONDS",
        "HA_DISCOVERY", "HA_DISCOVERY_PREFIX",
    ):
        monkeypatch.delenv(name, raising=False)


def test_missing_tpc_raises(monkeypatch):
    monkeypatch.delenv("OVAPI_TPC", raising=False)
    with pytest.raises(RuntimeError, match="OVAPI_TPC"):
        load_settings()


def test_poll_interval_clamped_to_fair_use_minimum(monkeypatch):
    monkeypatch.setenv("POLL_INTERVAL_SECONDS", "5")
    assert load_settings().poll_interval_seconds == MIN_POLL_INTERVAL_SECONDS


def test_poll_interval_clamped_to_maximum(monkeypatch):
    monkeypatch.setenv("POLL_INTERVAL_SECONDS", "999999")
    assert load_settings().poll_interval_seconds == MAX_POLL_INTERVAL_SECONDS


def test_invalid_port_raises(monkeypatch):
    monkeypatch.setenv("PORT", "70000")
    with pytest.raises(RuntimeError, match="PORT"):
        load_settings()


def test_base_url_trailing_slash_is_stripped(monkeypatch):
    monkeypatch.setenv("OVAPI_BASE_URL", "http://v0.ovapi.nl/")
    assert load_settings().base_url == "http://v0.ovapi.nl"


def test_base_url_requires_http_scheme(monkeypatch):
    monkeypatch.setenv("OVAPI_BASE_URL", "ftp://v0.ovapi.nl")
    with pytest.raises(RuntimeError, match="OVAPI_BASE_URL"):
        load_settings()


def test_negative_limit_becomes_unlimited(monkeypatch):
    monkeypatch.setenv("LIMIT", "-3")
    assert load_settings().limit == 0

def test_invalid_non_numeric_port_falls_back(monkeypatch):
    monkeypatch.setenv("PORT", "not-a-number")
    assert load_settings().port == 8000


def test_multiple_tpcs_are_split_and_deduplicated(monkeypatch):
    monkeypatch.setenv("OVAPI_TPC", " 54460131, 54460130 ,54460131,")
    settings = load_settings()
    assert settings.tpc == "54460131,54460130"
    assert settings.stops == ("54460131", "54460130")


def test_walk_minutes(monkeypatch):
    monkeypatch.setenv("WALK_MINUTES", "7")
    assert load_settings().walk_minutes == 7
    monkeypatch.setenv("WALK_MINUTES", "500")
    assert load_settings().walk_minutes == 0
    monkeypatch.delenv("WALK_MINUTES")
    assert load_settings().walk_minutes == 0


def test_mqtt_disabled_without_host(monkeypatch):
    monkeypatch.delenv("MQTT_HOST", raising=False)
    assert load_settings().mqtt is None


def test_mqtt_settings(monkeypatch):
    monkeypatch.setenv("MQTT_HOST", "broker")
    monkeypatch.setenv("MQTT_TOPIC_BASE", "/bus/")
    monkeypatch.setenv("MQTT_PUBLISH_INTERVAL_SECONDS", "5")
    monkeypatch.setenv("HA_DISCOVERY", "false")
    mqtt = load_settings().mqtt
    assert mqtt.host == "broker"
    assert mqtt.port == 1883
    assert mqtt.topic_base == "bus"
    assert mqtt.status_topic == "bus/status"
    assert mqtt.publish_interval_seconds == 15
    assert mqtt.ha_discovery is False


def test_mqtt_invalid_port_raises(monkeypatch):
    monkeypatch.setenv("MQTT_HOST", "broker")
    monkeypatch.setenv("MQTT_PORT", "70000")
    with pytest.raises(RuntimeError, match="MQTT_PORT"):
        load_settings()
