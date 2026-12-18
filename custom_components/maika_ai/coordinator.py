"""Polling coordinator for Maika AI (Phase 2).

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

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from typing import Any

from .api import (
    MaikaAuthError,
    MaikaClient,
    MaikaError,
    find_device_payload,
)
from .const import (
    CONF_CHIME_ENABLED,
    CONF_MEDIA_BASE_URL,
    CONF_TTS_ENTITY_ID,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)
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


# How long a just-commanded volume is protected from a stale REST poll.
# Observed on the real speaker (Gate 2, 2026-12-17): the REST device
# record kept reporting the old volume (50) after SetVolume, so the
# 60-second poll overwrote the optimistic 30% back to 50%. Live volume
# in the protocol research arrives over the push stream, not REST.
# We therefore hold the commanded value briefly, log the mismatch, and
# accept the cloud value once the window expires (no permanent fake
# state: if the cloud never confirms, the cloud wins and we warn).
PENDING_VOLUME_GRACE_SECONDS = 150.0


class SpeakerStore:
    """Speaker state with stale-keeping and new-speaker detection."""

    def __init__(self, now_fn: Callable[[], float] = time.monotonic) -> None:
        self._now = now_fn
        # serial -> {volume, muted, expires, warned}
        self._pending_volume: dict[str, dict[str, Any]] = {}
        self._live: dict[str, dict[str, Any]] = {}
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
        self.speakers = {
            serial: self._reconcile_pending(speaker)
            for serial, speaker in result.speakers.items()
        }
        # Live push fields survive REST polls (the record lags).
        for serial, live in self._live.items():
            if serial in self.speakers and live:
                self.apply_live(serial, live)
        if new:
            _LOGGER.info("MAIKA discovery found %s new speaker(s)", len(new))
            for callback in list(self._new_callbacks):
                callback(new)
        return self.speakers

    def _reconcile_pending(self, speaker: Speaker) -> Speaker:
        """Hold a just-commanded volume against a stale REST poll.

        Confirmed (poll matches) -> clear. Still in grace and poll
        differs -> keep commanded value, warn once. Grace expired and
        poll still differs -> cloud wins, warn that the command was
        never confirmed by the cloud record.
        """
        pending = self._pending_volume.get(speaker.device_id)
        if pending is None:
            return speaker
        from .models import volume_percent

        polled = volume_percent(speaker)
        if polled == pending["volume"]:
            del self._pending_volume[speaker.device_id]
            return speaker
        if self._now() <= pending["expires"]:
            if not pending["warned"]:
                pending["warned"] = True
                _LOGGER.warning(
                    "MAIKA cloud record still reports volume %s after "
                    "SetVolume %s was accepted; holding commanded value "
                    "briefly while waiting for confirmation",
                    polled,
                    pending["volume"],
                )
            merged = {
                **speaker.attributes,
                "volume": pending["volume"],
                "_output_muted": pending["muted"],
                "device_id": speaker.device_id,
            }
            return normalize_speaker(merged) or speaker
        del self._pending_volume[speaker.device_id]
        _LOGGER.warning(
            "MAIKA cloud never confirmed SetVolume %s (record reports "
            "%s); accepting cloud value",
            pending["volume"],
            polled,
        )
        return speaker

    # Fields the push stream reports live; they win over the REST
    # record, which was observed to lag far behind real state.
    LIVE_FIELDS = ("volume", "mute", "current_playback", "latest_playlist")

    def apply_live(self, serial: str, fields: dict[str, Any]) -> Speaker | None:
        """Merge push-stream live fields into a known speaker.

        A live volume is cloud-confirmed, so it also clears any
        pending-volume hold. Unknown serials are ignored (discovery
        owns speaker creation).
        """
        current = self.speakers.get(serial)
        if current is None:
            return None
        live = {
            key: sanitize(fields[key])
            for key in self.LIVE_FIELDS
            if key in fields
        }
        if not live:
            return current
        self._live.setdefault(serial, {}).update(live)
        if "volume" in live:
            self._pending_volume.pop(serial, None)
        merged = {**current.attributes, **live, "device_id": serial}
        updated = normalize_speaker(merged) or replace(
            current, attributes=merged
        )
        self.speakers[serial] = updated
        return updated

    def pending_volume(self, serial: str) -> dict[str, Any] | None:
        """Current unconfirmed commanded volume, for diagnostics/tests."""
        pending = self._pending_volume.get(serial)
        return dict(pending) if pending else None

    def patch(self, serial: str, changes: dict[str, Any]) -> Speaker | None:
        """Apply a confirmed local change (after a command succeeds)."""
        current = self.speakers.get(serial)
        if current is None:
            return None
        clean = sanitize(changes)
        merged = {**current.attributes, **clean}
        merged["device_id"] = serial
        if "volume" in clean:
            try:
                volume = max(0, min(100, round(float(clean["volume"]))))
            except (TypeError, ValueError):
                volume = None
            if volume is not None:
                muted = bool(clean.get("_output_muted", volume == 0))
                merged["volume"] = volume
                merged["_output_muted"] = muted
                self._pending_volume[serial] = {
                    "volume": volume,
                    "muted": muted,
                    "expires": self._now() + PENDING_VOLUME_GRACE_SECONDS,
                    "warned": False,
                }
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


class MaikaAiCoordinator(DataUpdateCoordinator):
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
        self.entry = entry
        options = getattr(entry, "options", {}) or {}
        self.media_base_url = str(options.get(CONF_MEDIA_BASE_URL) or "")
        self.tts_entity_id = str(options.get(CONF_TTS_ENTITY_ID) or "")
        self.chime_enabled = bool(options.get(CONF_CHIME_ENABLED, True))
        self._announce_locks: dict[str, asyncio.Lock] = {}
        self._cast_tasks: set[asyncio.Task] = set()
        self.store = SpeakerStore()
        self.voices: list[dict[str, Any]] = []
        self._voices_fetched_at = 0.0
        self._listening_registered = False
        self.last_voice_command: dict[str, dict[str, Any]] = {}
        self._seen_voice_messages: dict[str, float] = {}
        client.on_frame = self._on_stream_frame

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
        """Reflect a successful command locally and notify entities.

        A volume change also schedules a verification poll a few
        seconds later; SpeakerStore holds the commanded value against
        a stale REST record during the grace window and logs if the
        cloud never confirms it.
        """
        if self.store.patch(serial, changes) is not None:
            self.data = self.store.speakers
            self.async_update_listeners()
            if "volume" in changes and getattr(self, "hass", None) is not None:
                self.hass.async_create_task(self._async_verify_volume())

    async def _async_verify_volume(self) -> None:
        import asyncio

        await asyncio.sleep(3)
        try:
            await self.async_request_refresh()
        except Exception:  # verification is best-effort; poll continues
            _LOGGER.debug("MAIKA volume verification refresh failed", exc_info=True)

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
        # Ask each speaker to push live volume/playback over /connect;
        # the REST record alone lags too far behind to trust.
        if getattr(self, "hass", None) is not None:
            for serial in speakers:
                self.hass.async_create_task(
                    self._async_safe(self.client.async_request_device_info(serial))
                )
            self._async_register_listening()
        return speakers

    async def _async_safe(self, coro: Any) -> None:
        try:
            await coro
        except MaikaError as err:
            _LOGGER.debug("Background MAIKA command failed: %s", err)

    def _async_register_listening(self) -> None:
        """Register conversation/media mirroring once per stream session."""
        if self._listening_registered or not self.client.stream_connected.is_set():
            return
        if getattr(self, "hass", None) is None or not self.store.speakers:
            return
        self._listening_registered = True
        for serial in self.store.speakers:
            for kind in ("conversation", "media_control"):
                self.hass.async_create_task(
                    self._async_safe(self.client.async_start_listening(serial, kind))
                )

    # -------------------------------------------------------- push stream
    def _on_stream_frame(self, frame: dict[str, Any]) -> None:
        header = frame.get("header")
        if not isinstance(header, dict):
            # Handshake frame: (re)register mirroring for this session.
            if frame.get("session_id"):
                self._listening_registered = False
                self._async_register_listening()
            return
        payload = frame.get("payload") if isinstance(frame.get("payload"), dict) else {}
        name = str(header.get("name", ""))
        namespace = str(header.get("namespace", ""))
        if name.lower() == "deviceinfo" and namespace.lower() == "clientinformation":
            record = find_device_payload(payload)
            speaker = normalize_speaker(record)
            if speaker is not None:
                if self.store.apply_live(speaker.device_id, speaker.attributes):
                    self.data = self.store.speakers
                    self.async_update_listeners()
            return
        if header.get("type") == "speakerConversationResponse":
            text = header.get("rawSpeech")
            if not isinstance(text, str) or not text.strip():
                return
            message_id = str(
                header.get("messageId") or header.get("sessionId") or text
            )
            now = time.monotonic()
            self._seen_voice_messages = {
                key: seen
                for key, seen in self._seen_voice_messages.items()
                if now - seen < 120
            }
            if message_id in self._seen_voice_messages:
                return
            self._seen_voice_messages[message_id] = now
            serial = self._serial_from_frame(header, payload)
            info = {"text": text.strip(), "time": time.time()}
            if serial:
                self.last_voice_command[serial] = info
            _LOGGER.debug("MAIKA voice command mirrored from speaker")
            if getattr(self, "hass", None) is not None:
                self.hass.bus.async_fire(
                    "maika_ai_voice_command",
                    {"device_id": serial, "text": text.strip()},
                )
            self.async_update_listeners()

    def _serial_from_frame(
        self, header: dict[str, Any], payload: dict[str, Any]
    ) -> str | None:
        for source in (header, payload, find_device_payload(payload)):
            for key in ("device_id", "deviceId", "serial_number", "serialNumber"):
                value = source.get(key)
                if value and str(value) in self.store.speakers:
                    return str(value)
        if len(self.store.speakers) == 1:
            return next(iter(self.store.speakers))
        return None


    # ------------------------------------------------------ Phase 3 audio
    async def async_cast(
        self, serial: str, url: str, title: str | None = None
    ) -> None:
        """Cast an audio URL; verify playback honestly afterwards.

        State is patched to "loading" (not playing) until the cloud
        record confirms playback. If the record shows the URL loaded
        but paused -- a behaviour observed in the protocol research --
        one Resume is sent. If nothing confirms, we log a diagnosis
        instead of faking a playing state.
        """
        await self.client.async_cast_media(serial, url, title=title)
        self.patch_speaker(
            serial,
            {
                "local_media_info": {
                    "status": "loading",
                    "title": title or "",
                    "url": url,
                    "source": "cast",
                }
            },
        )
        if getattr(self, "hass", None) is not None:
            task = self.hass.async_create_task(
                self._async_verify_cast(serial, url)
            )
            self._cast_tasks.add(task)
            task.add_done_callback(self._cast_tasks.discard)

    async def _async_verify_cast(self, serial: str, url: str) -> None:
        """Confirm cast playback from live push state, not the REST record.

        The REST device record was observed (2026-12-17/18, chime, TTS
        and a long public MP3) to never reflect cast playback, while
        GetDeviceInfo answers over /connect carry current_playback.
        So: request device info a few times, judge the live fields,
        and send one Resume only when the speaker reports this URL
        loaded but paused. Nothing is faked when unconfirmed.
        """
        from .models import media_metadata, playback_status

        for delay in (2.5, 4.0, 6.0):
            await asyncio.sleep(delay)
            await self._async_safe(self.client.async_request_device_info(serial))
            await asyncio.sleep(1.5)
            speaker = self.store.speakers.get(serial)
            if speaker is None:
                continue
            playback = speaker.attributes.get("current_playback")
            if not isinstance(playback, dict) or not playback:
                continue
            status = playback_status(speaker)
            if status == "playing":
                _LOGGER.debug("MAIKA cast confirmed playing (live state)")
                return
            loaded_url = media_metadata(speaker).get("source")
            attrs = (playback.get("payload") or {}).get("playbackAttributes") or {}
            if isinstance(attrs, dict) and attrs.get("url"):
                loaded_url = attrs["url"]
            if status == "paused" and loaded_url == url:
                _LOGGER.info(
                    "MAIKA speaker loaded cast URL but is paused; sending Resume"
                )
                try:
                    await self.client.async_playback(serial, "Resume")
                except MaikaError as err:
                    _LOGGER.warning("MAIKA Resume after cast failed: %s", err)
                return
        _LOGGER.warning(
            "MAIKA cast sent but live playback not confirmed for speaker "
            "%s (stream_connected=%s); the speaker may be unable to "
            "fetch the URL, or the cloud did not hand the command over. "
            "State left unconfirmed",
            serial,
            self.client.stream_connected.is_set(),
        )

    async def async_announce(
        self,
        serial: str,
        play: Any,
        *,
        volume: int | None = None,
        wait_seconds: float = 0.0,
    ) -> None:
        """Run one announcement on a speaker, serialized per speaker.

        ``play`` is an async callable that starts the audio. With a
        dedicated announcement volume, the previous volume is restored
        after ``wait_seconds`` (estimated speech/chime duration). The
        per-speaker lock is held for the whole announcement so queued
        announcements never overlap on the same speaker.
        """
        from .models import volume_percent

        lock = self._announce_locks.setdefault(serial, asyncio.Lock())
        async with lock:
            previous: int | None = None
            if volume is not None:
                speaker = self.store.speakers.get(serial)
                previous = volume_percent(speaker) if speaker else None
                target = max(0, min(100, int(volume)))
                await self.client.async_set_volume(serial, target)
                self.patch_speaker(
                    serial, {"volume": target, "_output_muted": target == 0}
                )
            try:
                await play()
                if wait_seconds > 0:
                    await asyncio.sleep(wait_seconds)
            finally:
                if volume is not None and previous is not None:
                    try:
                        await self.client.async_set_volume(serial, previous)
                        self.patch_speaker(
                            serial,
                            {"volume": previous, "_output_muted": previous == 0},
                        )
                    except MaikaError as err:
                        _LOGGER.warning(
                            "MAIKA could not restore volume after "
                            "announcement: %s",
                            err,
                        )
