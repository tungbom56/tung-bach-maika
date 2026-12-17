"""Polling coordinator for TUNG BACH MAIKA (Phase 2).

The state machine (SpeakerStore) is pure Python and unit-tested offline;
the Home Assistant DataUpdateCoordinator wrapper is a thin shell around it.

Rules learned from the MAIKA Direct 0-speaker failure:
- A refresh that returns zero usable speakers must never silently
  overwrite previously known speakers. The old data is kept, flagged
  stale, and the redacted diagnosis is recorded.
- New speakers appearing after setup are surfaced via callbacks so
  Phase 2 platforms can add entities without a reload.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from typing import Any

from .api import MaikaAuthError, MaikaClient, MaikaError
from .const import DEFAULT_SCAN_INTERVAL, DOMAIN
from .models import DiscoveryResult, Speaker, normalize_speaker, sanitize

_LOGGER = logging.getLogger(__name__)

try:  # Home Assistant runtime
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
    from homeassistant.exceptions import ConfigEntryAuthFailed
    from homeassistant.helpers.update_coordinator import (
        DataUpdateCoordinator,
        UpdateFailed,
    )

    _HAS_HA = True
except ImportError:  # Offline unit tests: minimal stand-ins, never shipped logic
    _HAS_HA = False

    class ConfigEntryAuthFailed(Exception):  # type: ignore[no-redef]
        """Stand-in for offline tests."""

    class UpdateFailed(Exception):  # type: ignore[no-redef]
        """Stand-in for offline tests."""

    class DataUpdateCoordinator:  # type: ignore[no-redef]
        """Stand-in base so the module imports without Home Assistant."""

        def __init__(self, hass: Any, logger: Any, **kwargs: Any) -> None:
            self.hass = hass
            self.data: Any = None
            self.config_entry = kwargs.get("config_entry")
            self.last_update_success = True

        def async_update_listeners(self) -> None:
            """Stand-in: no listeners offline."""

        async def async_request_refresh(self) -> None:
            """Stand-in: refresh immediately offline."""
            self.data = await self._async_update_data()  # type: ignore[attr-defined]


class SpeakerStore:
    """Speaker state with stale-keeping and new-speaker detection."""

    def __init__(self) -> None:
        self.speakers: dict[str, Speaker] = {}
        self.last_result: DiscoveryResult | None = None
        self.last_empty_result: DiscoveryResult | None = None
        self.stale: bool = False
        self.consecutive_empty: int = 0
        self._new_callbacks: list[Callable[[list[Speaker]], None]] = []

    def add_new_speaker_callback(
        self, callback: Callable[[list[Speaker]], None]
    ) -> Callable[[], None]:
        """Register for speakers first seen after setup (Phase 2 hook)."""
        self._new_callbacks.append(callback)

        def _remove() -> None:
            if callback in self._new_callbacks:
                self._new_callbacks.remove(callback)

        return _remove

    def apply(self, result: DiscoveryResult) -> dict[str, Speaker]:
        """Apply one discovery result; returns the current speaker map.

        Raises UpdateFailed only when we have never seen a speaker and
        discovery is empty, so setup visibly retries instead of loading
        a silent 0-speaker entry.
        """
        self.last_result = result
        if result.accepted_count == 0:
            self.consecutive_empty += 1
            self.last_empty_result = result
            if self.speakers:
                self.stale = True
                _LOGGER.warning(
                    "MAIKA discovery returned 0 usable speakers; keeping "
                    "%s known speaker(s) as stale. Diagnosis: %s",
                    len(self.speakers),
                    result.diagnostic_summary(),
                )
                return self.speakers
            raise UpdateFailed(
                "MAIKA discovery returned no usable speakers: "
                + result.diagnostic_summary()
            )
        self.consecutive_empty = 0
        self.stale = False
        new = [s for serial, s in result.speakers.items() if serial not in self.speakers]
        self.speakers = dict(result.speakers)
        if new:
            _LOGGER.info("MAIKA discovery found %s new speaker(s)", len(new))
            for callback in list(self._new_callbacks):
                callback(new)
        return self.speakers

    def patch(self, serial: str, changes: dict[str, Any]) -> Speaker | None:
        """Apply a confirmed local change (after a command succeeds)."""
        current = self.speakers.get(serial)
        if current is None:
            return None
        merged = {**current.attributes, **sanitize(changes)}
        merged["device_id"] = serial
        updated = normalize_speaker(merged) or replace(
            current, attributes=merged
        )
        self.speakers[serial] = updated
        return updated

    def redacted(self) -> dict[str, Any]:
        return {
            "speaker_count": len(self.speakers),
            "stale": self.stale,
            "consecutive_empty": self.consecutive_empty,
            "last_discovery": self.last_result.redacted() if self.last_result else None,
            "last_empty_discovery": (
                self.last_empty_result.redacted() if self.last_empty_result else None
            ),
        }


class TungBachMaikaCoordinator(DataUpdateCoordinator):
    """Poll the MAIKA cloud for the account's speakers."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: MaikaClient,
        scan_interval: int = DEFAULT_SCAN_INTERVAL,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=timedelta(seconds=scan_interval),
            config_entry=entry,
        )
        self.client = client
        self.store = SpeakerStore()
        self.voices: list[dict[str, Any]] = []
        self._voices_fetched_at = 0.0

    @property
    def voice_options(self) -> list[str]:
        """Selectable TTS voice codes from the cloud voice list."""
        options: list[str] = []
        for voice in self.voices:
            for key in ("code", "id", "name"):
                if voice.get(key):
                    code = str(voice[key])
                    if code not in options:
                        options.append(code)
                    break
        return options

    def patch_speaker(self, serial: str, changes: dict[str, Any]) -> None:
        """Reflect a successful command locally and notify entities."""
        if self.store.patch(serial, changes) is not None:
            self.data = self.store.speakers
            self.async_update_listeners()

    async def _async_refresh_voices(self) -> None:
        if self.voices and time.monotonic() - self._voices_fetched_at < 3600:
            return
        try:
            voices = await self.client.async_get_tts_voices()
        except MaikaError as err:
            _LOGGER.debug("MAIKA voice list unavailable: %s", err)
            return
        if voices:
            self.voices = voices
            self._voices_fetched_at = time.monotonic()

    async def _async_update_data(self) -> dict[str, Speaker]:
        try:
            result = await self.client.async_discover_speakers()
        except MaikaAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except MaikaError as err:
            raise UpdateFailed(str(err)) from err
        speakers = self.store.apply(result)
        await self._async_refresh_voices()
        return speakers
