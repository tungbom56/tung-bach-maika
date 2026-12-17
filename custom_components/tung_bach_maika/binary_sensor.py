"""Binary sensors for TUNG BACH MAIKA speakers (Phase 2)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import TungBachMaikaEntity, setup_speaker_entities
from .models import Speaker, attr, attr_bool, wifi_connected


def _device_active(speaker: Speaker) -> bool | None:
    try:
        return int(attr(speaker, "status")) == 1
    except (TypeError, ValueError):
        return None


def _warranty_active(speaker: Speaker) -> bool | None:
    value = attr(speaker, "warranty_expire_date")
    if not isinstance(value, str) or not value:
        return None
    try:
        expires = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return expires > datetime.now(timezone.utc)


@dataclass(frozen=True, kw_only=True)
class _Description(BinarySensorEntityDescription):
    value_fn: Callable[[Speaker], bool | None]


DESCRIPTIONS = (
    _Description(
        key="online",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        value_fn=lambda s: s.online,
    ),
    _Description(
        key="wifi_connected",
        device_class=BinarySensorDeviceClass.CONNECTIVITY,
        value_fn=wifi_connected,
    ),
    _Description(
        key="available_to_call",
        icon="mdi:phone",
        value_fn=lambda s: attr_bool(s, "available_to_call"),
    ),
    _Description(
        key="favorite",
        icon="mdi:star",
        value_fn=lambda s: attr_bool(s, "is_favorite"),
    ),
    _Description(
        key="device_active",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:check-decagram",
        value_fn=_device_active,
    ),
    _Description(
        key="warranty_active",
        entity_category=EntityCategory.DIAGNOSTIC,
        icon="mdi:shield-check",
        value_fn=_warranty_active,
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
            TungBachMaikaBinarySensor(coordinator, serial, description)
            for description in DESCRIPTIONS
        ],
    )


class TungBachMaikaBinarySensor(TungBachMaikaEntity, BinarySensorEntity):
    """One boolean speaker state; unknown when the cloud omits it."""

    entity_description: _Description

    def __init__(self, coordinator: Any, serial: str, description: _Description) -> None:
        super().__init__(coordinator, serial, description.key)
        self.entity_description = description

    @property
    def is_on(self) -> bool | None:
        speaker = self.speaker
        return self.entity_description.value_fn(speaker) if speaker else None
