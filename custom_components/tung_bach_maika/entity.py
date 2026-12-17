"""Base entity for TUNG BACH MAIKA speakers (Phase 2).

One Home Assistant device per speaker, keyed by serial. Platforms use
``setup_speaker_entities`` so speakers discovered after setup get their
entities without a reload, and no unique_id is ever added twice.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import TungBachMaikaCoordinator
from .models import Speaker, attr_text

_LOGGER = logging.getLogger(__name__)


def setup_speaker_entities(
    entry: ConfigEntry,
    coordinator: TungBachMaikaCoordinator,
    async_add_entities: AddConfigEntryEntitiesCallback,
    factory: Callable[[str], Iterable[Any]],
) -> None:
    """Add entities for known speakers now and new speakers later."""
    known: set[str] = set()

    def _add(speakers: Iterable[Speaker]) -> None:
        fresh = [s for s in speakers if s.device_id not in known]
        if not fresh:
            return
        entities: list[Any] = []
        for speaker in fresh:
            known.add(speaker.device_id)
            entities.extend(factory(speaker.device_id))
        if entities:
            async_add_entities(entities)

    _add(list(coordinator.store.speakers.values()))
    remove = coordinator.store.add_new_speaker_callback(_add)
    entry.async_on_unload(remove)


class TungBachMaikaEntity(CoordinatorEntity[TungBachMaikaCoordinator]):
    """Common speaker entity: identity, device info, availability."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: TungBachMaikaCoordinator,
        serial: str,
        key: str | None,
        unique_suffix: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._serial = serial
        # ``key=None`` is for the device's main entity (media_player):
        # it carries no translation key and takes the device name via
        # ``_attr_name = None``. A translation ``name: null`` entry must
        # never be used for this -- HA's translation loader rejects
        # None values and the whole integration fails to set up
        # (0.3.0-alpha incident on the real HA, fixed in 0.3.1-alpha).
        self._attr_unique_id = f"{serial}_{unique_suffix or key}"
        self._attr_translation_key = key

    @property
    def speaker(self) -> Speaker | None:
        return self.coordinator.store.speakers.get(self._serial)

    @property
    def available(self) -> bool:
        return super().available and self.speaker is not None

    @property
    def device_info(self) -> DeviceInfo:
        speaker = self.speaker
        name = "Loa MAIKA"
        info = DeviceInfo(identifiers={(DOMAIN, self._serial)}, name=name)
        if speaker is not None:
            info["name"] = speaker.calling_name or speaker.name or name
            info["manufacturer"] = attr_text(speaker, "manufacturer") or "MAIKA"
            if speaker.model:
                info["model"] = speaker.model
            if speaker.firmware_version:
                info["sw_version"] = speaker.firmware_version
            info["serial_number"] = self._serial
            if speaker.room:
                info["suggested_area"] = speaker.room
        return info

    async def _async_command(self, awaitable: Any) -> None:
        """Run a client command, surfacing failures to the caller."""
        await awaitable
