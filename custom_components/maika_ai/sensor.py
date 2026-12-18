"""Sensors for Maika AI speakers (Phase 2).

Read-only values straight from the real speaker record. A field the
cloud does not provide stays unknown; nothing is fabricated. The full
serial is deliberately not a sensor (it lives in the device registry).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import MaikaAiEntity, setup_speaker_entities
from .models import (
    Speaker,
    attr,
    attr_text,
    media_metadata,
    playback_status,
    volume_percent,
    wifi_signal,
    wifi_ssid,
)


def _timestamp(speaker: Speaker, key: str) -> datetime | None:
    value = attr(speaker, key)
    if isinstance(value, (int, float)) and value > 0:
        seconds = value / 1000 if value > 10**11 else value
        return datetime.fromtimestamp(seconds, tz=timezone.utc)
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


@dataclass(frozen=True, kw_only=True)
class _Description(SensorEntityDescription):
    value_fn: Callable[[Speaker], Any]


DESCRIPTIONS = (
    _Description(
        key="volume",
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        icon="mdi:volume-high",
        value_fn=volume_percent,
    ),
    _Description(
        key="playback_status",
        icon="mdi:play-circle-outline",
        value_fn=playback_status,
    ),
    _Description(
        key="media_title",
        icon="mdi:music-note",
        value_fn=lambda s: media_metadata(s).get("title"),
    ),
    _Description(
        key="media_artist",
        icon="mdi:account-music",
        value_fn=lambda s: media_metadata(s).get("artist"),
    ),
    _Description(
        key="media_source",
        icon="mdi:cast-audio",
        value_fn=lambda s: media_metadata(s).get("source"),
    ),
    _Description(
        key="firmware_version",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:chip",
        value_fn=lambda s: s.firmware_version,
    ),
    _Description(
        key="firmware_update_status",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:update",
        value_fn=lambda s: attr_text(s, "firmware_update_status"),
    ),
    _Description(
        key="wifi_ssid",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:wifi",
        value_fn=wifi_ssid,
    ),
    _Description(
        key="wifi_signal",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:wifi-strength-2",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=wifi_signal,
    ),
    _Description(
        key="model",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:speaker",
        value_fn=lambda s: s.model,
    ),
    _Description(
        key="room",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:floor-plan",
        value_fn=lambda s: s.room,
    ),
    _Description(
        key="default_language",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:translate",
        value_fn=lambda s: attr_text(s, "default_language"),
    ),
    _Description(
        key="activated_at",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:calendar-check",
        value_fn=lambda s: _timestamp(s, "activated_at"),
    ),
    _Description(
        key="warranty_expire_date",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:shield-clock",
        value_fn=lambda s: _timestamp(s, "warranty_expire_date"),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    setup_speaker_entities(
        entry,
        coordinator,
        async_add_entities,
        lambda serial: [
            *(
                MaikaAiSensor(coordinator, serial, description)
                for description in DESCRIPTIONS
            ),
            MaikaAiLastVoiceCommandSensor(coordinator, serial),
            MaikaAiLastVoiceResultSensor(coordinator, serial),
        ],
    )


class MaikaAiSensor(MaikaAiEntity, SensorEntity):
    """One read-only speaker value."""

    entity_description: _Description

    def __init__(self, coordinator: Any, serial: str, description: _Description) -> None:
        super().__init__(coordinator, serial, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> Any:
        speaker = self.speaker
        return self.entity_description.value_fn(speaker) if speaker else None


class MaikaAiLastVoiceCommandSensor(MaikaAiEntity, SensorEntity):
    """Last sentence recognized by the speaker (mirrored over /connect)."""

    _attr_icon = "mdi:microphone-message"

    def __init__(self, coordinator: Any, serial: str) -> None:
        super().__init__(coordinator, serial, "last_voice_command")

    @property
    def native_value(self) -> str | None:
        info = self.coordinator.last_voice_command.get(self._serial) or {}
        text = info.get("text")
        return str(text)[:255] if text else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        info = self.coordinator.last_voice_command.get(self._serial) or {}
        return {"time": info.get("time")} if info.get("time") else {}


class MaikaAiLastVoiceResultSensor(MaikaAiEntity, SensorEntity):
    """Result of the last voice command (local rule or Assist)."""

    _attr_icon = "mdi:check-decagram-outline"

    def __init__(self, coordinator: Any, serial: str) -> None:
        super().__init__(coordinator, serial, "last_voice_result")

    @property
    def native_value(self) -> str | None:
        result = self.coordinator.last_voice_result.get(self._serial) or {}
        if not result:
            return None
        if result.get("skipped"):
            return f"skipped:{result['skipped']}"
        handled = result.get("handled_by") or "unknown"
        return f"{handled}:{'success' if result.get('success') else 'failed'}"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        result = self.coordinator.last_voice_result.get(self._serial) or {}
        return {
            key: result.get(key)
            for key in ("command", "speech", "response_type", "action", "time")
            if result.get(key) not in (None, "")
        }
