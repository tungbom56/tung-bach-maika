"""Switches for TUNG BACH MAIKA speakers (Phase 2).

Only the physical microphone mute: the speaker ``mute`` field is its
state and Recording Mute/Unmute is the observed command.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import TungBachMaikaEntity, setup_speaker_entities
from .models import attr_bool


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
        lambda serial: [TungBachMaikaMicMuteSwitch(coordinator, serial)],
    )


class TungBachMaikaMicMuteSwitch(TungBachMaikaEntity, SwitchEntity):
    """On = microphone muted."""

    _attr_entity_category = EntityCategory.CONFIG
    _attr_icon = "mdi:microphone-off"

    def __init__(self, coordinator: Any, serial: str) -> None:
        super().__init__(coordinator, serial, "microphone_mute")

    @property
    def is_on(self) -> bool | None:
        speaker = self.speaker
        return attr_bool(speaker, "mute") if speaker else None

    async def _async_set(self, muted: bool) -> None:
        await self.coordinator.client.async_set_mic_mute(self._serial, muted)
        self.coordinator.patch_speaker(self._serial, {"mute": muted})

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_set(False)
