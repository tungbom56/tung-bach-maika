"""Media player for Maika AI speakers (Phase 2).

Control goes through the MAIKA cloud command channel (SetVolume,
PlaybackController Pause/Resume/Next/Previous). There is no native
Stop directive in the observed protocol, so Stop sends Pause -- this
is documented, not disguised. The speaker ``mute`` field is the
physical microphone mute, NOT output mute, so volume mute is
implemented as volume 0 with restore of the previous level.
Phase 3 adds cast (async_play_media / browse) over the observed
CommandHandOver/AudioPlayer.Play protocol; TTS from Home Assistant
arrives through the same path (tts.speak -> media-source -> cast).
Playback after cast is verified against the cloud record, never
faked. Seek/repeat/shuffle remain unsupported (no protocol support
observed).
"""

from __future__ import annotations

from typing import Any

from homeassistant.components import media_source
from homeassistant.components.media_player import (
    BrowseMedia,
    MediaPlayerDeviceClass,
    MediaPlayerEntity,
    MediaPlayerEntityFeature,
    MediaPlayerState,
    MediaType,
    async_process_play_media_url,
)
from homeassistant.exceptions import HomeAssistantError
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import MaikaError
from .audio import CastUrlError, rewrite_ha_url, stream_format_for, validate_cast_url
from .entity import MaikaAiEntity, setup_speaker_entities
from .models import attr_bool, media_metadata, playback_status, volume_percent

import logging

_LOGGER = logging.getLogger(__name__)

_DEFAULT_RESTORE_VOLUME = 30


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up one media player per speaker (including later speakers)."""
    coordinator = entry.runtime_data
    setup_speaker_entities(
        entry,
        coordinator,
        async_add_entities,
        lambda serial: [MaikaAiMediaPlayer(coordinator, serial)],
    )


class MaikaAiMediaPlayer(MaikaAiEntity, MediaPlayerEntity):
    """A MAIKA speaker as a media player."""

    _attr_device_class = MediaPlayerDeviceClass.SPEAKER
    _attr_name = None  # main entity of the device: use the device name
    _attr_supported_features = (
        MediaPlayerEntityFeature.VOLUME_SET
        | MediaPlayerEntityFeature.VOLUME_STEP
        | MediaPlayerEntityFeature.VOLUME_MUTE
        | MediaPlayerEntityFeature.PLAY
        | MediaPlayerEntityFeature.PAUSE
        | MediaPlayerEntityFeature.STOP
        | MediaPlayerEntityFeature.NEXT_TRACK
        | MediaPlayerEntityFeature.PREVIOUS_TRACK
        | MediaPlayerEntityFeature.PLAY_MEDIA
        | MediaPlayerEntityFeature.BROWSE_MEDIA
    )

    def __init__(self, coordinator: Any, serial: str) -> None:
        # Main entity of the device: no translation key, name comes
        # from the device (_attr_name = None above). unique_id keeps
        # the stable "media_player" suffix.
        super().__init__(coordinator, serial, None, unique_suffix="media_player")
        self._volume_before_mute: int | None = None

    # ------------------------------------------------------------- state
    @property
    def state(self) -> MediaPlayerState:
        speaker = self.speaker
        if speaker is None or speaker.online is False:
            return MediaPlayerState.OFF
        status = playback_status(speaker)
        if status == "playing":
            return MediaPlayerState.PLAYING
        if status == "paused":
            return MediaPlayerState.PAUSED
        return MediaPlayerState.IDLE

    @property
    def volume_level(self) -> float | None:
        speaker = self.speaker
        percent = volume_percent(speaker) if speaker else None
        return percent / 100 if percent is not None else None

    @property
    def is_volume_muted(self) -> bool | None:
        """Output mute only -- never the microphone ``mute`` field.

        The explicit flag set by our own mute/unmute/volume commands
        wins; otherwise mute is exactly volume 0. (Gate 2 showed the
        flag and volume disagreeing when a stale poll overwrote the
        optimistic volume; the store now holds commanded volume.)
        """
        speaker = self.speaker
        if speaker is None:
            return None
        explicit = attr_bool(speaker, "_output_muted")
        if explicit is not None:
            return explicit
        percent = volume_percent(speaker)
        return percent == 0 if percent is not None else None

    @property
    def _metadata(self) -> dict[str, Any]:
        return media_metadata(self.speaker) if self.speaker else {}

    @property
    def media_title(self) -> str | None:
        value = self._metadata.get("title")
        return str(value) if value else None

    @property
    def media_artist(self) -> str | None:
        value = self._metadata.get("artist")
        return str(value) if value else None

    @property
    def media_album_name(self) -> str | None:
        value = self._metadata.get("album")
        return str(value) if value else None

    @property
    def media_duration(self) -> int | None:
        return self._metadata.get("duration")

    @property
    def media_position(self) -> int | None:
        return self._metadata.get("position")

    @property
    def media_image_url(self) -> str | None:
        value = self._metadata.get("image_url")
        return str(value) if value else None

    @property
    def source(self) -> str | None:
        value = self._metadata.get("source")
        return str(value) if value else None

    # ----------------------------------------------------------- commands
    async def _async_set_volume_percent(
        self, percent: int, *, muted: bool | None = None
    ) -> None:
        percent = max(0, min(100, percent))
        await self.coordinator.client.async_set_volume(self._serial, percent)
        self.coordinator.patch_speaker(
            self._serial,
            {"volume": percent, "_output_muted": percent == 0 if muted is None else muted},
        )

    async def async_set_volume_level(self, volume: float) -> None:
        percent = round(max(0.0, min(1.0, volume)) * 100)
        if percent > 0:
            self._volume_before_mute = percent
        await self._async_set_volume_percent(percent)

    async def async_volume_up(self) -> None:
        current = volume_percent(self.speaker) if self.speaker else None
        await self._async_set_volume_percent((current or 0) + 5)

    async def async_volume_down(self) -> None:
        current = volume_percent(self.speaker) if self.speaker else None
        await self._async_set_volume_percent((current or 0) - 5)

    async def async_mute_volume(self, mute: bool) -> None:
        if mute:
            current = volume_percent(self.speaker) if self.speaker else None
            if current:
                self._volume_before_mute = current
            await self._async_set_volume_percent(0, muted=True)
        else:
            await self._async_set_volume_percent(
                self._volume_before_mute or _DEFAULT_RESTORE_VOLUME, muted=False
            )

    async def _async_playback(self, command: str, status: str) -> None:
        await self.coordinator.client.async_playback(self._serial, command)
        speaker = self.speaker
        current = playback_status(speaker) if speaker else None
        has_content = bool(self.media_title) or current in ("playing", "paused")
        if not has_content:
            # Resume with nothing queued does nothing on the speaker
            # (verified Gate 2): do not fake a playing state. Real
            # play/pause verification needs cast/TTS content (Phase 3).
            _LOGGER.info(
                "MAIKA %s sent with no queued content; state left as %s",
                command,
                current or "idle",
            )
            return
        info = dict(speaker.attributes.get("local_media_info") or {}) if speaker else {}
        if not isinstance(info, dict):
            info = {}
        info["status"] = status
        self.coordinator.patch_speaker(self._serial, {"local_media_info": info})

    async def async_media_play(self) -> None:
        await self._async_playback("Resume", "playing")

    async def async_media_pause(self) -> None:
        await self._async_playback("Pause", "paused")

    async def async_media_stop(self) -> None:
        # No native Stop in the observed protocol: Stop == Pause.
        await self.async_media_pause()

    async def async_media_next_track(self) -> None:
        await self.coordinator.client.async_playback(self._serial, "Next")

    async def async_media_previous_track(self) -> None:
        await self.coordinator.client.async_playback(self._serial, "Previous")


    # ------------------------------------------------------------- cast
    async def async_browse_media(
        self,
        media_content_type: MediaType | str | None = None,
        media_content_id: str | None = None,
    ) -> BrowseMedia:
        """Browse HA media sources (local files, TTS, radio add-ons)."""
        return await media_source.async_browse_media(
            self.hass,
            media_content_id,
            content_filter=lambda item: (
                item.media_content_type is None
                or item.media_content_type.startswith("audio/")
            ),
        )

    async def async_play_media(
        self, media_type: MediaType | str, media_id: str, **kwargs: Any
    ) -> None:
        """Cast an audio URL / HA media-source item to the speaker.

        Supports direct http(s) URLs (MP3/AAC/WAV/radio streams) and
        ``media-source://`` ids -- which is also how Home Assistant
        TTS (Wyoming/Google Translate/any configured provider) reaches
        the speaker via ``tts.speak``. HA-hosted URLs are rewritten to
        the configured speaker-reachable base when set. Signed media
        URLs are passed through untouched and never logged.
        """
        title: str | None = None
        extra = kwargs.get("extra") or {}
        if isinstance(extra, dict):
            metadata = extra.get("metadata") if isinstance(extra.get("metadata"), dict) else {}
            title = metadata.get("title") or extra.get("title")
        url = media_id
        if media_source.is_media_source_id(url):
            item = await media_source.async_resolve_media(
                self.hass, url, self.entity_id
            )
            url = item.url
            title = title or getattr(item, "title", None)
        url = async_process_play_media_url(self.hass, url)
        ha_port = getattr(getattr(self.hass, "http", None), "server_port", None) or 8123
        url = rewrite_ha_url(
            url,
            self.coordinator.media_base_url,
            internal_url=getattr(self.hass.config, "internal_url", None),
            ha_port=ha_port,
        )
        try:
            url = validate_cast_url(url, str(media_type) if media_type else None)
        except CastUrlError as err:
            raise HomeAssistantError(str(err)) from err
        try:
            await self.coordinator.async_cast(self._serial, url, title)
        except MaikaError as err:
            raise HomeAssistantError(f"MAIKA cast thất bại: {err}") from err
