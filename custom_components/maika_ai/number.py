"""Number entities for Maika AI speakers (Phase 2): volume."""

from __future__ import annotations

from typing import Any

from homeassistant.components.number import NumberEntity, NumberMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import MaikaAiEntity, setup_speaker_entities
from .models import volume_percent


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
        lambda serial: [MaikaAiVolumeNumber(coordinator, serial)],
    )


class MaikaAiVolumeNumber(MaikaAiEntity, NumberEntity):
    """Speaker volume 0-100%, written via the SetVolume command."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:volume-high"
    _attr_native_min_value = 0
    _attr_native_max_value = 100
    _attr_native_step = 1
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_mode = NumberMode.SLIDER

    def __init__(self, coordinator: Any, serial: str) -> None:
        super().__init__(coordinator, serial, "volume_level")

    @property
    def native_value(self) -> float | None:
        speaker = self.speaker
        percent = volume_percent(speaker) if speaker else None
        return float(percent) if percent is not None else None

    async def async_set_native_value(self, value: float) -> None:
        percent = max(0, min(100, round(value)))
        await self.coordinator.client.async_set_volume(self._serial, percent)
        self.coordinator.patch_speaker(
            self._serial, {"volume": percent, "_output_muted": percent == 0}
        )
