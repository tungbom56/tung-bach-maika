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
    CONF_VOICE_AGENT_ID,
    CONF_VOICE_ASSIST_ENABLED,
    CONF_VOICE_FEEDBACK,
    CONF_VOICE_KEYWORD,
    CONF_VOICE_LOCAL_RULES,
    CONF_VOICE_VOLUME,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
)
from .models import DiscoveryResult, Speaker, normalize_speaker, sanitize
from .voice import (
    FEEDBACK_BOTH,
    FEEDBACK_CHIME,
    FEEDBACK_MODES,
    FEEDBACK_TTS,
    LocalAction,
    VoiceGuard,
    assist_speech,
    assist_succeeded,
    parse_local_rule,
    strip_keyword,
)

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
        # Prune per-speaker caches for speakers gone from discovery so
        # stale live/pending state cannot resurrect or leak, and drop
        # live playback for speakers discovery now reports offline --
        # never keep showing "playing" for an offline speaker.
        for cache in (self._live, self._pending_volume):
            for serial in [s for s in cache if s not in self.speakers]:
                del cache[serial]
        for serial, speaker in self.speakers.items():
            if speaker.online is False:
                self._live.pop(serial, None)
        # Live push fields survive REST polls (the record lags).
        for serial, live in list(self._live.items()):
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
        # Voice-to-Assist settings (opt-in; see voice.py for protocol
        # limits). Options reload the entry, so these are read once.
        self.voice_assist_enabled = bool(
            options.get(CONF_VOICE_ASSIST_ENABLED, False)
        )
        self.voice_agent_id = str(options.get(CONF_VOICE_AGENT_ID) or "").strip()
        self.voice_keyword = str(options.get(CONF_VOICE_KEYWORD) or "").strip()
        feedback = str(options.get(CONF_VOICE_FEEDBACK) or FEEDBACK_CHIME)
        self.voice_feedback = feedback if feedback in FEEDBACK_MODES else FEEDBACK_CHIME
        try:
            voice_volume = int(options.get(CONF_VOICE_VOLUME) or 0)
        except (TypeError, ValueError):
            voice_volume = 0
        # 0 means "keep the speaker's current volume" for feedback.
        self.voice_volume = voice_volume if 1 <= voice_volume <= 100 else None
        self.voice_local_rules = bool(options.get(CONF_VOICE_LOCAL_RULES, True))
        self._voice_guard = VoiceGuard()
        self._voice_conversation_ids: dict[str, str] = {}
        self._volume_before_voice_mute: dict[str, int] = {}
        self.last_voice_result: dict[str, dict[str, Any]] = {}
        self._announce_locks: dict[str, asyncio.Lock] = {}
        self._cast_tasks: set[asyncio.Task] = set()
        # Every background task the coordinator spawns is tracked here
        # and cancelled on entry unload (async_cancel_background_tasks), so no task
        # keeps sending commands after the integration is removed.
        self._background_tasks: set[asyncio.Task] = set()
        self._verify_volume_task: asyncio.Task | None = None
        self._device_info_pending: set[str] = set()
        self._shutting_down = False
        self.store = SpeakerStore()
        self.voices: list[dict[str, Any]] = []
        self._voices_fetched_at = 0.0
        # Listening registration is tracked per (serial, kind) and only
        # marked done after the cloud accepts StartListening; a failed
        # registration is retried on the next poll instead of silently
        # losing voice mirroring for the whole stream session (the
        # 2026-12-18 "bật đèn phòng khách" utterance never reached HA).
        self._listening_done: set[tuple[str, str]] = set()
        self._listening_pending: set[tuple[str, str]] = set()
        self.listening_failures = 0
        self.stream_frames = 0
        self.voice_frames = 0
        self.last_voice_frame_at: float | None = None
        self.last_voice_command: dict[str, dict[str, Any]] = {}
        self._seen_voice_messages: dict[str, float] = {}
        client.on_frame = self._on_stream_frame

    def _spawn(self, coro: Any) -> asyncio.Task | None:
        """Spawn a tracked background task (cancelled on unload)."""
        if self._shutting_down or getattr(self, "hass", None) is None:
            coro.close()
            return None
        task = self.hass.async_create_task(coro)
        if task is None:  # defensive: HA always returns a Task
            return None
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    async def async_cancel_background_tasks(self) -> None:
        """Cancel all coordinator background tasks (entry unload)."""
        self._shutting_down = True
        tasks = list(self._background_tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._background_tasks.clear()
        self._cast_tasks.clear()
        self._verify_volume_task = None
        self._device_info_pending.clear()
        self._listening_pending.clear()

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
                # Debounce: rapid volume changes share one verify poll.
                if (
                    self._verify_volume_task is None
                    or self._verify_volume_task.done()
                ):
                    self._verify_volume_task = self._spawn(
                        self._async_verify_volume()
                    )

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
                if serial in self._device_info_pending:
                    continue
                self._device_info_pending.add(serial)
                self._spawn(self._async_request_device_info(serial))
            self._async_register_listening()
        return speakers

    async def _async_safe(self, coro: Any) -> None:
        try:
            await coro
        except MaikaError as err:
            _LOGGER.debug("Background MAIKA command failed: %s", err)

    async def _async_request_device_info(self, serial: str) -> None:
        try:
            await self._async_safe(
                self.client.async_request_device_info(serial)
            )
        finally:
            self._device_info_pending.discard(serial)

    def _async_register_listening(self) -> None:
        """Register conversation/media mirroring for this stream session.

        Called on handshake and on every poll; registrations already
        accepted by the cloud are skipped, failed ones are retried.
        """
        if not self.client.stream_connected.is_set():
            return
        if getattr(self, "hass", None) is None or not self.store.speakers:
            return
        for serial in self.store.speakers:
            for kind in ("conversation", "media_control"):
                key = (serial, kind)
                if key in self._listening_done or key in self._listening_pending:
                    continue
                self._listening_pending.add(key)
                self._spawn(self._async_start_listening(serial, kind))

    async def _async_start_listening(self, serial: str, kind: str) -> None:
        key = (serial, kind)
        try:
            await self.client.async_start_listening(serial, kind)
        except Exception as err:  # noqa: BLE001 - retry on next poll
            self.listening_failures += 1
            _LOGGER.warning(
                "MAIKA StartListening (%s) failed, will retry on next "
                "refresh: %s",
                kind,
                err,
            )
        else:
            self._listening_done.add(key)
            _LOGGER.info("MAIKA listening registered (%s)", kind)
        finally:
            self._listening_pending.discard(key)

    def stream_diagnostics(self) -> dict[str, Any]:
        """Redacted push-stream/voice counters for diagnostics."""
        return {
            "stream_connected": self.client.stream_connected.is_set(),
            "stream_frames": self.stream_frames,
            "voice_frames": self.voice_frames,
            "last_voice_frame_at": self.last_voice_frame_at,
            "listening_registered": sorted(
                kind for _serial, kind in self._listening_done
            ),
            "listening_pending": sorted(
                kind for _serial, kind in self._listening_pending
            ),
            "listening_failures": self.listening_failures,
            "voice_assist_enabled": self.voice_assist_enabled,
        }

    # -------------------------------------------------------- push stream
    def _on_stream_frame(self, frame: dict[str, Any]) -> None:
        self.stream_frames += 1
        header = frame.get("header")
        if not isinstance(header, dict):
            # Handshake frame: (re)register mirroring for this session.
            if frame.get("session_id"):
                self._listening_done.clear()
                self._listening_pending.clear()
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
        if str(header.get("type", "")).casefold() != "speakerconversationresponse":
            return
        # The recognized sentence has been seen as rawSpeech and as
        # raw_speech, in the header or the payload; accept every
        # variant instead of dropping the utterance silently.
        text = None
        for source in (header, payload):
            for key in ("rawSpeech", "raw_speech"):
                value = source.get(key)
                if isinstance(value, str) and value.strip():
                    text = value.strip()
                    break
            if text:
                break
        if not text:
            _LOGGER.warning(
                "MAIKA voice frame without recognized text "
                "(header keys: %s)",
                sorted(header),
            )
            return
        # Dedupe only on a real per-message id. A session id can repeat
        # across turns and the sentence itself can legitimately be
        # repeated, so neither may suppress a new command; the
        # VoiceGuard still collapses mirror duplicates within 8 s.
        message_id = None
        for source in (header, payload):
            for key in (
                "messageId",
                "message_id",
                "dialogRequestId",
                "dialog_request_id",
            ):
                if source.get(key):
                    message_id = str(source[key])
                    break
            if message_id:
                break
        now = time.monotonic()
        self._seen_voice_messages = {
            key: seen
            for key, seen in self._seen_voice_messages.items()
            if now - seen < 120
        }
        if message_id is not None:
            if message_id in self._seen_voice_messages:
                return
            self._seen_voice_messages[message_id] = now
        self.voice_frames += 1
        self.last_voice_frame_at = time.time()
        serial = self._serial_from_frame(header, payload)
        info = {"text": text, "time": time.time()}
        if serial:
            self.last_voice_command[serial] = info
        # Info level (without the sentence itself) so a real test is
        # visible in the HA log: frame arrived vs never arrived is the
        # first thing to know when a spoken command does nothing.
        _LOGGER.info(
            "MAIKA voice command received from speaker "
            "(assist_enabled=%s)",
            self.voice_assist_enabled,
        )
        if getattr(self, "hass", None) is not None:
            self.hass.bus.async_fire(
                "maika_ai_voice_command",
                {"device_id": serial, "text": text},
            )
            if self.voice_assist_enabled:
                self._spawn(
                    self.async_process_voice_text(
                        serial, text, source="speaker"
                    )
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


    # ---------------------------------------------- voice-to-Assist
    async def async_process_voice_text(
        self,
        serial: str | None,
        text: str,
        *,
        source: str = "speaker",
        feedback: bool | None = None,
    ) -> dict[str, Any]:
        """Process one recognized sentence (speaker mirror or test).

        Order: opt-in check -> keyword filter -> duplicate/echo guard
        -> transparent local music/volume rule for this speaker ->
        Home Assistant Assist (exposed entities only; that allowlist
        is HA's own mechanism). Feedback chime/TTS only after the
        result is known; success chime only on real success. The
        speaker may still answer on its own in parallel -- the
        protocol gives no way to suppress that (see voice.py).
        """
        result: dict[str, Any] = {
            "text": text.strip(),
            "source": source,
            "success": False,
            "handled_by": None,
            "speech": "",
            "time": time.time(),
        }
        if serial is None:
            if len(self.store.speakers) == 1:
                serial = next(iter(self.store.speakers))
            else:
                # Source serial is not reliably in the frame; with
                # several speakers we cannot attribute safely.
                result["skipped"] = "unknown_speaker"
                _LOGGER.warning(
                    "MAIKA voice command ignored: source speaker unknown "
                    "and account has %s speakers",
                    len(self.store.speakers),
                )
                return result
        if source == "speaker" and not self.voice_assist_enabled:
            result["skipped"] = "disabled"
            self._record_voice_result(serial, result)
            return result
        command = strip_keyword(text, self.voice_keyword)
        if command is None:
            result["skipped"] = "keyword"
            self._record_voice_result(serial, result)
            return result
        result["command"] = command
        if source == "speaker":
            reason = self._voice_guard.check(serial, command)
            if reason:
                result["skipped"] = reason
                _LOGGER.info("MAIKA voice command skipped (%s)", reason)
                self._record_voice_result(serial, result)
                return result
        action = parse_local_rule(command) if self.voice_local_rules else None
        try:
            if action is not None:
                result.update(await self._async_local_voice_action(serial, action))
            else:
                result.update(await self._async_assist_voice(serial, command))
        except Exception as err:  # noqa: BLE001 - report, never crash stream
            _LOGGER.warning("MAIKA voice processing failed: %s", err)
            result["error"] = str(err)
        self._record_voice_result(serial, result)
        want_feedback = self.voice_feedback != "none" if feedback is None else feedback
        if want_feedback and getattr(self, "hass", None) is not None:
            await self._async_voice_feedback(serial, result)
        return result

    def _record_voice_result(self, serial: str, result: dict[str, Any]) -> None:
        self.last_voice_result[serial] = dict(result)
        info = self.last_voice_command.setdefault(serial, {})
        info.setdefault("text", result.get("text", ""))
        info["result"] = {
            key: result.get(key)
            for key in ("success", "handled_by", "speech", "skipped")
        }
        if getattr(self, "hass", None) is not None:
            self.hass.bus.async_fire(
                "maika_ai_voice_result",
                {
                    "device_id": serial,
                    "text": result.get("command") or result.get("text"),
                    "success": bool(result.get("success")),
                    "handled_by": result.get("handled_by"),
                    "speech": result.get("speech", ""),
                },
            )
        self.async_update_listeners()

    async def _async_local_voice_action(
        self, serial: str, action: LocalAction
    ) -> dict[str, Any]:
        """Execute a local music/volume rule; verify from live state."""
        from .models import playback_status, volume_percent

        speaker = self.store.speakers.get(serial)
        current = volume_percent(speaker) if speaker else None
        if action.kind in {"resume", "pause", "next", "previous"}:
            command = {
                "resume": "Resume",
                "pause": "Pause",
                "next": "Next",
                "previous": "Previous",
            }[action.kind]
            await self.client.async_playback(serial, command)
            await self._async_safe(self.client.async_request_device_info(serial))
            await asyncio.sleep(1.0)
            speaker = self.store.speakers.get(serial)
            status = playback_status(speaker) if speaker else None
            expected = {"resume": "playing", "pause": "paused"}.get(action.kind)
            verified = status == expected if expected else status is not None
            return {
                "success": True,
                "handled_by": "local_rule",
                "action": action.kind,
                "verified": verified,
                "playback_status": status,
                "speech": "",
            }
        if action.kind == "mute":
            if current:
                self._volume_before_voice_mute[serial] = current
            target = 0
        elif action.kind == "unmute":
            target = self._volume_before_voice_mute.pop(serial, 30)
        elif action.kind == "volume_set":
            target = int(action.value or 0)
        elif action.kind == "volume_up":
            target = min(100, (current or 0) + int(action.value or 10))
        elif action.kind == "volume_down":
            target = max(0, (current if current is not None else 10) - int(action.value or 10))
        else:  # pragma: no cover - parse_local_rule bounds the kinds
            return {"success": False, "handled_by": "local_rule", "speech": ""}
        await self.client.async_set_volume(serial, target)
        self.patch_speaker(
            serial, {"volume": target, "_output_muted": target == 0}
        )
        return {
            "success": True,
            "handled_by": "local_rule",
            "action": action.kind,
            "volume": target,
            "verified": True,
            "speech": "",
        }

    async def _async_assist_voice(
        self, serial: str, command: str
    ) -> dict[str, Any]:
        """Forward to HA Assist; only exposed entities can be controlled."""
        from homeassistant.components import conversation
        from homeassistant.core import Context

        result = await conversation.async_converse(
            self.hass,
            command,
            self._voice_conversation_ids.get(serial),
            Context(),
            language="vi",
            agent_id=self.voice_agent_id or None,
        )
        conversation_id = getattr(result, "conversation_id", None)
        if conversation_id:
            self._voice_conversation_ids[serial] = str(conversation_id)
        response = getattr(result, "response", None)
        response_type = getattr(response, "response_type", None)
        return {
            "success": assist_succeeded(response_type),
            "handled_by": "assist",
            "response_type": str(
                getattr(response_type, "value", response_type) or ""
            ),
            "speech": assist_speech(response),
        }

    async def _async_voice_feedback(
        self, serial: str, result: dict[str, Any]
    ) -> None:
        """Confirmation chime and/or TTS after the result is known."""
        from .audio import clean_origin, estimate_speech_seconds

        success = bool(result.get("success"))
        mode = self.voice_feedback
        try:
            if mode in (FEEDBACK_CHIME, FEEDBACK_BOTH) and self.chime_enabled:
                base = clean_origin(self.media_base_url) or clean_origin(
                    getattr(self.hass.config, "internal_url", None)
                )
                if base:
                    kind = "success" if success else "failure"
                    url = f"{base}/maika_ai_static/chime_{kind}.wav"

                    async def _chime() -> None:
                        await self.async_cast(serial, url, title=f"Âm báo {kind}")

                    await self.async_announce(
                        serial,
                        _chime,
                        volume=self.voice_volume,
                        wait_seconds=1.0 if self.voice_volume else 0.0,
                    )
            if mode in (FEEDBACK_TTS, FEEDBACK_BOTH):
                speech = str(result.get("speech") or "").strip()
                if not speech and not success:
                    speech = "Em chưa hiểu lệnh, anh nói lại giúp em nhé."
                if speech:
                    await self._async_speak_feedback(
                        serial, speech, estimate_speech_seconds(speech)
                    )
        except Exception as err:  # noqa: BLE001 - feedback is best-effort
            _LOGGER.warning("MAIKA voice feedback failed: %s", err)

    async def _async_speak_feedback(
        self, serial: str, speech: str, wait_seconds: float
    ) -> None:
        # Register before speaking so the mirrored echo is ignored.
        self._voice_guard.note_spoken(serial, speech)
        entity_id = self._media_player_entity_id(serial)
        tts_entity_id = self.tts_entity_id
        if not tts_entity_id:
            candidates = self.hass.states.async_entity_ids("tts")
            tts_entity_id = candidates[0] if len(candidates) == 1 else ""
        if not entity_id or not tts_entity_id:
            _LOGGER.debug(
                "MAIKA voice TTS feedback skipped: player=%s tts=%s",
                bool(entity_id),
                bool(tts_entity_id),
            )
            return

        async def _play() -> None:
            await self.hass.services.async_call(
                "tts",
                "speak",
                {
                    "entity_id": tts_entity_id,
                    "media_player_entity_id": entity_id,
                    "message": speech,
                    "cache": True,
                },
                blocking=True,
            )

        await self.async_announce(
            serial,
            _play,
            volume=self.voice_volume,
            wait_seconds=wait_seconds if self.voice_volume else 0.0,
        )

    def _media_player_entity_id(self, serial: str) -> str | None:
        try:
            from homeassistant.helpers import entity_registry as er

            return er.async_get(self.hass).async_get_entity_id(
                "media_player", DOMAIN, f"{serial}_media_player"
            )
        except Exception:  # noqa: BLE001 - registry unavailable offline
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
            task = self._spawn(self._async_verify_cast(serial, url))
            if task is not None:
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
