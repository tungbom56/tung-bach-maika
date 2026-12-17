"""Buttons for TUNG BACH MAIKA speakers (Phase 2): refresh, restart."""

from __future__ import annotations

from typing import Any

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import TungBachMaikaEntity, setup_speaker_entities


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
            TungBachMaikaRefreshButton(coordinator, serial),
            TungBachMaikaRestartButton(coordinator, serial),
        ],
    )


class TungBachMaikaRefreshButton(TungBachMaikaEntity, ButtonEntity):
    """Re-poll the account's speakers from the MAIKA cloud."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:refresh"

    def __init__(self, coordinator: Any, serial: str) -> None:
        super().__init__(coordinator, serial, "refresh")

    async def async_press(self) -> None:
        await self.coordinator.async_request_refresh()


class TungBachMaikaRestartButton(TungBachMaikaEntity, ButtonEntity):
    """Restart the speaker via the observed Reboot command.

    Never pressed automatically; only on explicit user action.
    """

    _attr_entity_category = EntityCategory.CONFIG
    _attr_device_class = ButtonDeviceClass.RESTART

    def __init__(self, coordinator: Any, serial: str) -> None:
        super().__init__(coordinator, serial, "restart")

    async def async_press(self) -> None:
        await self.coordinator.client.async_reboot(self._serial)
