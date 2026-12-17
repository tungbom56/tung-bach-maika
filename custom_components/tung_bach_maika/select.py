"""Selects for writable TUNG BACH MAIKA speaker settings (Phase 2).

Writes go through the allowlisted REST PUT; the TTS voice options come
from the account's real voice list (coordinator cache), never invented.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import WAKEWORD_RESPONSE_OPTIONS, WAKEWORD_SENSITIVITY_OPTIONS
from .entity import TungBachMaikaEntity, setup_speaker_entities
from .models import Speaker, attr_text, voice_code


@dataclass(frozen=True, kw_only=True)
class _Description(SelectEntityDescription):
    api_field: str
    value_fn: Callable[[Speaker], str | None]


DESCRIPTIONS = (
    _Description(
        key="tts_voice",
        entity_category=EntityCategory.CONFIG,
        icon="mdi:account-voice",
        api_field="tts_voice",
        value_fn=voice_code,
    ),
    _Description(
        key="wakeword_sensitivity",
        entity_category=EntityCategory.CONFIG,
        icon="mdi:ear-hearing",
        options=list(WAKEWORD_SENSITIVITY_OPTIONS),
        api_field="wakeword_sensitivity_level",
        value_fn=lambda s: attr_text(s, "wakeword_sensitivity_level"),
    ),
    _Description(
        key="wakeword_response",
        entity_category=EntityCategory.CONFIG,
        icon="mdi:bell-ring",
        options=list(WAKEWORD_RESPONSE_OPTIONS),
        api_field="wakeword_response_type",
        value_fn=lambda s: attr_text(s, "wakeword_response_type"),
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
            TungBachMaikaSelect(coordinator, serial, description)
            for description in DESCRIPTIONS
        ],
    )


class TungBachMaikaSelect(TungBachMaikaEntity, SelectEntity):
    """One writable speaker setting with fixed/real options."""

    entity_description: _Description

    def __init__(self, coordinator: Any, serial: str, description: _Description) -> None:
        super().__init__(coordinator, serial, description.key)
        self.entity_description = description

    @property
    def current_option(self) -> str | None:
        speaker = self.speaker
        return self.entity_description.value_fn(speaker) if speaker else None

    @property
    def options(self) -> list[str]:
        if self.entity_description.key == "tts_voice":
            options = list(self.coordinator.voice_options)
        else:
            options = list(self.entity_description.options or [])
        current = self.current_option
        if current and current not in options:
            options.append(current)
        return options

    async def async_select_option(self, option: str) -> None:
        if option not in self.options:
            raise ValueError(f"Unsupported option for {self.entity_description.key}")
        speaker = self.speaker
        if speaker is None:
            raise ValueError("Speaker is not available")
        field = self.entity_description.api_field
        await self.coordinator.client.async_update_speaker(
            speaker.internal_id, self._serial, {field: option}
        )
        self.coordinator.patch_speaker(self._serial, {field: option})
        await self.coordinator.async_request_refresh()
