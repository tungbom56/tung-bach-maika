"""Services for Maika AI Phase 3: speak (TTS) and chime.

- ``maika_ai.speak``: text + target media_player(s) + optional
  announcement volume. Uses a Home Assistant TTS provider already
  configured by the user (Wyoming Vietnamese, Google Translate, ...)
  through the standard ``tts.speak`` service, which resolves to a
  media-source item and casts it via the media player's play_media.
  No paid API is involved.
- ``maika_ai.chime``: play the built-in success/failure confirmation
  tone (self-generated WAV, served by HA as a static file). Only ever
  plays when called; can be disabled in options.

Announcements are serialized per speaker (queue) and the previous
volume is restored after the estimated duration when a dedicated
announcement volume is given.
"""

from __future__ import annotations

import logging
from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er

from .audio import CHIME_KINDS, clean_origin, estimate_speech_seconds
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

SERVICE_SPEAK = "speak"
SERVICE_CHIME = "chime"
SERVICE_PROCESS_VOICE_TEXT = "process_voice_text"
STATIC_URL_PREFIX = "/maika_ai_static"

_SPEAK_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): vol.Any(str, [str]),
        vol.Required("message"): str,
        vol.Optional("tts_entity_id"): str,
        vol.Optional("language"): str,
        vol.Optional("volume"): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
    }
)
_PROCESS_VOICE_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): vol.Any(str, [str]),
        vol.Required("message"): str,
        vol.Optional("feedback", default=False): bool,
    }
)
_CHIME_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): vol.Any(str, [str]),
        vol.Optional("kind", default="success"): vol.In(CHIME_KINDS),
        vol.Optional("volume"): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
    }
)


def _targets(hass: HomeAssistant, entity_ids: Any) -> list[tuple[Any, str, str]]:
    """Resolve media_player entity_ids to (coordinator, serial, entity_id)."""
    if isinstance(entity_ids, str):
        entity_ids = [entity_ids]
    registry = er.async_get(hass)
    coordinators = list((hass.data.get(DOMAIN) or {}).values())
    resolved: list[tuple[Any, str, str]] = []
    for entity_id in entity_ids:
        entry = registry.async_get(entity_id)
        if entry is None or entry.platform != DOMAIN:
            raise HomeAssistantError(
                f"{entity_id} không phải loa Maika AI; hãy chọn media_player của loa MAIKA"
            )
        suffix = "_media_player"
        if not entry.unique_id.endswith(suffix):
            raise HomeAssistantError(f"{entity_id} không phải media_player của loa MAIKA")
        serial = entry.unique_id[: -len(suffix)]
        coordinator = next(
            (c for c in coordinators if serial in c.store.speakers), None
        )
        if coordinator is None:
            raise HomeAssistantError(f"Loa của {entity_id} chưa được tải trong Maika AI")
        resolved.append((coordinator, serial, entity_id))
    if not resolved:
        raise HomeAssistantError("Chưa chọn loa MAIKA nào")
    return resolved


def _pick_tts_entity(hass: HomeAssistant, coordinator: Any, requested: str | None) -> str:
    if requested:
        return requested
    if coordinator.tts_entity_id:
        return coordinator.tts_entity_id
    candidates = hass.states.async_entity_ids("tts")
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise HomeAssistantError(
            "Chưa có TTS provider nào trong Home Assistant (ví dụ Wyoming "
            "Vietnamese hoặc Google Translate)"
        )
    raise HomeAssistantError(
        "Có nhiều TTS provider; hãy chọn tts_entity_id hoặc đặt trong tùy chọn Maika AI"
    )


async def _async_speak(hass: HomeAssistant, call: ServiceCall) -> None:
    message = str(call.data["message"]).strip()
    if not message:
        raise HomeAssistantError("Nội dung đọc đang trống")
    volume = call.data.get("volume")
    for coordinator, serial, entity_id in _targets(hass, call.data["entity_id"]):
        tts_entity_id = _pick_tts_entity(
            hass, coordinator, call.data.get("tts_entity_id")
        )

        async def _play(
            entity_id: str = entity_id, tts_entity_id: str = tts_entity_id
        ) -> None:
            data: dict[str, Any] = {
                "entity_id": tts_entity_id,
                "media_player_entity_id": entity_id,
                "message": message,
                "cache": True,
            }
            if call.data.get("language"):
                data["language"] = call.data["language"]
            await hass.services.async_call("tts", "speak", data, blocking=True)

        await coordinator.async_announce(
            serial,
            _play,
            volume=volume,
            wait_seconds=estimate_speech_seconds(message) if volume is not None else 0.0,
        )


async def _async_chime(hass: HomeAssistant, call: ServiceCall) -> None:
    kind = call.data.get("kind", "success")
    volume = call.data.get("volume")
    for coordinator, serial, _entity_id in _targets(hass, call.data["entity_id"]):
        if not coordinator.chime_enabled:
            raise HomeAssistantError(
                "Âm báo xác nhận đang tắt trong tùy chọn Maika AI"
            )
        base = clean_origin(coordinator.media_base_url) or clean_origin(
            getattr(hass.config, "internal_url", None)
        )
        if not base:
            raise HomeAssistantError(
                "Chưa biết địa chỉ Home Assistant mà loa tải được; hãy đặt "
                "'Địa chỉ HA cho loa' trong tùy chọn Maika AI"
            )
        url = f"{base}{STATIC_URL_PREFIX}/chime_{kind}.wav"

        async def _play(
            coordinator: Any = coordinator, serial: str = serial, url: str = url
        ) -> None:
            await coordinator.async_cast(serial, url, title=f"Âm báo {kind}")

        await coordinator.async_announce(
            serial, _play, volume=volume, wait_seconds=1.0 if volume is not None else 0.0
        )


async def _async_process_voice_text(
    hass: HomeAssistant, call: ServiceCall
) -> dict[str, Any]:
    """Test voice-to-Assist with text, as if spoken to the speaker.

    Works even while voice-to-Assist is disabled in options (it is an
    explicit manual test), but keyword/local-rule/feedback settings
    still apply; feedback is off unless requested.
    """
    message = str(call.data["message"]).strip()
    if not message:
        raise HomeAssistantError("Câu lệnh đang trống")
    results: dict[str, Any] = {}
    for coordinator, serial, entity_id in _targets(hass, call.data["entity_id"]):
        results[entity_id] = await coordinator.async_process_voice_text(
            serial,
            message,
            source="test",
            feedback=bool(call.data.get("feedback", False)),
        )
    return {"results": results}


def async_register_services(hass: HomeAssistant) -> None:
    """Register speak/chime once for the whole integration."""
    if hass.services.has_service(DOMAIN, SERVICE_SPEAK):
        return

    async def _speak(call: ServiceCall) -> None:
        await _async_speak(hass, call)

    async def _chime(call: ServiceCall) -> None:
        await _async_chime(hass, call)

    async def _process_voice(call: ServiceCall) -> dict[str, Any]:
        return await _async_process_voice_text(hass, call)

    hass.services.async_register(DOMAIN, SERVICE_SPEAK, _speak, schema=_SPEAK_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_CHIME, _chime, schema=_CHIME_SCHEMA)
    hass.services.async_register(
        DOMAIN,
        SERVICE_PROCESS_VOICE_TEXT,
        _process_voice,
        schema=_PROCESS_VOICE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )
