"""Text entities for writable TUNG BACH MAIKA speaker fields (Phase 2)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from homeassistant.components.text import TextEntity, TextEntityDescription, TextMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import TungBachMaikaEntity, setup_speaker_entities
from .models import attr_text


@dataclass(frozen=True, kw_only=True)
class _Description(TextEntityDescription):
    api_field: str


DESCRIPTIONS = (
    _Description(
        key="speaker_name",
        entity_category=EntityCategory.CONFIG,
        icon="mdi:rename-box",
        mode=TextMode.TEXT,
        api_field="name",
    ),
    _Description(
        key="calling_name",
        entity_category=EntityCategory.CONFIG,
        icon="mdi:account-voice",
        mode=TextMode.TEXT,
        api_field="calling_name",
    ),
    _Description(
        key="address",
        entity_category=EntityCategory.CONFIG,
        icon="mdi:map-marker",
        mode=TextMode.TEXT,
        api_field="address",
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
            TungBachMaikaText(coordinator, serial, description)
            for description in DESCRIPTIONS
        ],
    )


class TungBachMaikaText(TungBachMaikaEntity, TextEntity):
    """One writable speaker text field (allowlisted REST PUT)."""

    entity_description: _Description
    _attr_native_min = 0
    _attr_native_max = 255

    def __init__(self, coordinator: Any, serial: str, description: _Description) -> None:
        super().__init__(coordinator, serial, description.key)
        self.entity_description = description

    @property
    def native_value(self) -> str | None:
        speaker = self.speaker
        return attr_text(speaker, self.entity_description.api_field) if speaker else None

    async def async_set_value(self, value: str) -> None:
        speaker = self.speaker
        if speaker is None:
            raise ValueError("Speaker is not available")
        field = self.entity_description.api_field
        await self.coordinator.client.async_update_speaker(
            speaker.internal_id, self._serial, {field: value}
        )
        self.coordinator.patch_speaker(self._serial, {field: value})
        await self.coordinator.async_request_refresh()
