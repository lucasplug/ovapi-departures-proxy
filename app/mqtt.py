"""Optional MQTT push with Home Assistant MQTT Discovery.

Enabled by setting MQTT_HOST. Every MQTT_PUBLISH_INTERVAL_SECONDS the
departures of each configured stop are published retained to
``<MQTT_TOPIC_BASE>/<tpc>/state``; ``<MQTT_TOPIC_BASE>/status`` carries
online/offline (with a Last Will, so a crash shows up as offline).
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from typing import Any

import paho.mqtt.client as mqtt

from .config import MqttSettings, Settings
from .ovapi import OVAPI_TZ
from .poller import DepartureCache
from .views import build_view

logger = logging.getLogger(__name__)

# Number of departures included in the MQTT state payload when LIMIT is 0.
DEFAULT_MQTT_DEPARTURES = 10

# (object_id, name, value_template, extra config)
_SENSORS: tuple[tuple[str, str, str, dict[str, Any]], ...] = (
    (
        "next_departure",
        "Volgende vertrek",
        "{{ value_json.next.expected if value_json.next else None }}",
        {"device_class": "timestamp", "json_attributes_topic": None},
    ),
    (
        "minutes_until",
        "Minuten tot vertrek",
        "{{ value_json.next.minutes_until if value_json.next else None }}",
        {"unit_of_measurement": "min", "icon": "mdi:timer-outline"},
    ),
    (
        "next_line",
        "Volgende lijn",
        (
            "{{ (value_json.next.line ~ ' ' ~ value_json.next.destination)"
            " if value_json.next else None }}"
        ),
        {"icon": "mdi:bus"},
    ),
    (
        "delay",
        "Vertraging",
        "{{ value_json.next.delay_minutes if value_json.next else None }}",
        {"unit_of_measurement": "min", "icon": "mdi:clock-alert-outline"},
    ),
)


def state_topic(mqtt_settings: MqttSettings, tpc: str) -> str:
    return f"{mqtt_settings.topic_base}/{tpc}/state"


def build_state(
    settings: Settings, cache: DepartureCache, tpc: str, now: datetime
) -> dict[str, Any]:
    """The retained state payload of one stop."""
    view = build_view(
        cache,
        now,
        stop=tpc,
        line_filter=settings.line_filter,
        limit=settings.limit or DEFAULT_MQTT_DEPARTURES,
        walk_minutes=settings.walk_minutes,
    )
    view["next"] = view["departures"][0] if view["departures"] else None
    return view


def discovery_messages(settings: Settings, cache: DepartureCache) -> list[tuple[str, dict]]:
    """(topic, config) pairs for the HA sensors of every configured stop."""
    assert settings.mqtt is not None
    mqtt_settings = settings.mqtt
    messages: list[tuple[str, dict]] = []
    for tpc in settings.stops:
        name = cache.stop_names.get(tpc) or f"Halte {tpc}"
        device = {
            "identifiers": [f"ovapi_{tpc}"],
            "name": f"OV {name}",
            "manufacturer": "ovapi-departures-proxy",
            "model": "OVapi halte",
        }
        for object_id, label, template, extra in _SENSORS:
            unique_id = f"ovapi_{tpc}_{object_id}"
            config: dict[str, Any] = {
                "name": label,
                "unique_id": unique_id,
                "object_id": unique_id,
                "state_topic": state_topic(mqtt_settings, tpc),
                "value_template": template,
                "json_attributes_topic": state_topic(mqtt_settings, tpc),
                "availability_topic": mqtt_settings.status_topic,
                "device": device,
            }
            config.update(extra)
            # The timestamp sensor would duplicate the (large) attributes.
            config = {k: v for k, v in config.items() if v is not None}
            topic = f"{mqtt_settings.ha_discovery_prefix}/sensor/{unique_id}/config"
            messages.append((topic, config))
    return messages


class MqttPublisher:
    def __init__(self, settings: Settings) -> None:
        assert settings.mqtt is not None
        self.settings = settings
        self.mqtt_settings = settings.mqtt
        self.cache: DepartureCache | None = None
        self.discovery_sent_for: tuple[tuple[str, str | None], ...] | None = None
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
        if self.mqtt_settings.username:
            self.client.username_pw_set(self.mqtt_settings.username, self.mqtt_settings.password)
        self.client.will_set(self.mqtt_settings.status_topic, "offline", qos=1, retain=True)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.reconnect_delay_set(min_delay=1, max_delay=120)
        # connect_async: a broker that is not up yet must not crash the app.
        self.client.connect_async(self.mqtt_settings.host, self.mqtt_settings.port, keepalive=60)
        self.client.loop_start()

    def _on_connect(self, client, userdata, flags, reason_code, properties) -> None:
        if reason_code != 0:
            logger.warning("MQTT connection refused: %s", reason_code)
            return
        logger.info("Connected to MQTT broker %s", self.mqtt_settings.host)
        client.publish(self.mqtt_settings.status_topic, "online", qos=1, retain=True)
        # Re-send discovery on every (re)connect: HA may have restarted.
        self.discovery_sent_for = None
        if self.cache is not None:
            self.publish_discovery(self.cache)

    def _on_disconnect(self, client, userdata, flags, reason_code, properties) -> None:
        logger.warning("MQTT connection lost: %s", reason_code)

    def _publish(self, topic: str, payload: Any, retain: bool = True) -> None:
        message = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        self.client.publish(topic, message, qos=1, retain=retain)

    def publish_discovery(self, cache: DepartureCache) -> None:
        if not self.mqtt_settings.ha_discovery:
            return
        # Device names include the stop name, so resend once it is known.
        key = tuple((tpc, cache.stop_names.get(tpc)) for tpc in self.settings.stops)
        if key == self.discovery_sent_for:
            return
        for topic, config in discovery_messages(self.settings, cache):
            self._publish(topic, config)
        self.discovery_sent_for = key

    def publish_state(self, cache: DepartureCache, now: datetime | None = None) -> None:
        self.cache = cache
        if not self.client.is_connected():
            return
        self.publish_discovery(cache)
        now = now or datetime.now(OVAPI_TZ)
        for tpc in self.settings.stops:
            self._publish(
                state_topic(self.mqtt_settings, tpc),
                build_state(self.settings, cache, tpc, now),
            )

    def close(self) -> None:
        try:
            if self.client.is_connected():
                info = self.client.publish(
                    self.mqtt_settings.status_topic, "offline", qos=1, retain=True
                )
                info.wait_for_publish(timeout=5)
            self.client.disconnect()
        except Exception:
            logger.exception("Error while closing the MQTT connection")
        finally:
            self.client.loop_stop()


async def publish_loop(
    publisher: MqttPublisher, settings: Settings, cache: DepartureCache
) -> None:
    assert settings.mqtt is not None
    publisher.cache = cache
    interval = settings.mqtt.publish_interval_seconds
    logger.info(
        "MQTT push enabled: %s:%d topic=%s every %ds",
        settings.mqtt.host,
        settings.mqtt.port,
        settings.mqtt.topic_base,
        interval,
    )
    while True:
        try:
            publisher.publish_state(cache)
        except Exception:
            logger.exception("MQTT publish failed")
        await asyncio.sleep(interval)
