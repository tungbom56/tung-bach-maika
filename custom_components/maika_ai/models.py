"""Pure data models and discovery parsing for Maika AI.

No Home Assistant or aiohttp imports here, so this module is unit-testable
offline. Parsing never silently drops records: every rejected record is
counted with a redacted reason so a "0 speakers" result always carries a
diagnosis (the Phase 0 lesson from MAIKA Direct).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

# Field aliases observed in the MAIKA cloud payloads (Phase 0 audit of the
# MIT-licensed reference repositories; see README attribution).
_ALIASES = {
    "deviceId": "device_id",
    "deviceID": "device_id",
    "serialNumber": "device_id",
    "serial_number": "device_id",
    "serial": "device_id",
    "isOnline": "online",
    "is_online": "online",
    "callingName": "calling_name",
    "firmwareVersion": "firmware_version",
    "wifiSsid": "wifi_ssid",
    "wifi_ssid": "wifi_ssid",
    "ssid": "wifi_ssid",
    "roomName": "room",
    "modelName": "model",
    "currentPlayback": "current_playback",
    "latestPlaylist": "latest_playlist",
    "localMediaInfo": "local_media_info",
    "ttsVoice": "tts_voice",
    "wakeWordSensitivityLevel": "wakeword_sensitivity_level",
    "wakeWordResponseType": "wakeword_response_type",
    "availableToCall": "available_to_call",
    "isFavorite": "is_favorite",
    "firmwareUpdateStatus": "firmware_update_status",
    "warrantyExpireDate": "warranty_expire_date",
    "activatedAt": "activated_at",
    "defaultLanguage": "default_language",
}

# Any key whose name contains one of these fragments is dropped from
# speaker attributes entirely (never stored, logged or diagnosed). The
# real speaker record carries e.g. ``sip_password``/``sip_auth_user``;
# those must not survive normalization.
_SENSITIVE_FRAGMENTS = ("password", "token", "secret", "otp", "auth", "credential")

_LIST_KEYS = ("data", "devices", "items", "list", "results")
# Real-speaker type observed at Gate 1 (2026-12-17): "smart speaker".
_ACCEPTED_TYPES = frozenset(
    {"speaker", "maika", "smart speaker", "smart_speaker", "smart-speaker"}
)


def is_sensitive_key(key: Any) -> bool:
    """True when a field name looks like a credential/secret carrier."""
    name = str(key).strip().lower()
    return any(fragment in name for fragment in _SENSITIVE_FRAGMENTS)


def sanitize(value: Any) -> Any:
    """Recursively drop sensitive keys from dicts/lists."""
    if isinstance(value, dict):
        return {
            str(k): sanitize(v)
            for k, v in value.items()
            if not is_sensitive_key(k)
        }
    if isinstance(value, list):
        return [sanitize(item) for item in value]
    return value


def is_email(identifier: str) -> bool:
    """Return True when the login identifier looks like an email address."""
    return "@" in identifier.strip()


def normalize_login(identifier: str) -> str:
    """Normalize a login identifier the way the MAIKA app sends it.

    Emails are lower-cased; Vietnamese phone numbers become +84xxxxxxxxx.
    """
    value = identifier.strip()
    if is_email(value):
        return value.lower()
    digits = "".join(ch for ch in value if ch.isdigit() or ch == "+")
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    if digits.startswith("+840"):
        return "+84" + digits[4:]
    if digits.startswith("+84"):
        return digits
    if digits.startswith("840"):
        return "+84" + digits[3:]
    if digits.startswith("84"):
        return "+" + digits
    if digits.startswith("0"):
        return "+84" + digits[1:]
    return digits


def mask_login(login: str) -> str:
    """Mask a login identifier for titles/logs (never show it in full)."""
    value = normalize_login(login)
    if is_email(value):
        local, _, domain = value.partition("@")
        return f"{local[:1]}•••@{domain}" if local else f"•••@{domain}"
    return f"•••{value[-3:]}" if len(value) > 3 else "•••"


def mask_serial(serial: str) -> str:
    """Mask a speaker serial for diagnostics."""
    value = str(serial)
    if len(value) <= 4:
        return "•••"
    return f"{value[:2]}•••{value[-2:]}"


def _to_bool(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
    return None


@dataclass(frozen=True)
class Speaker:
    """One normalized speaker record (identity = serial)."""

    device_id: str  # serial number, the stable identity
    internal_id: Any = None  # cloud record id, used for detail lookups
    name: str | None = None
    calling_name: str | None = None
    online: bool | None = None
    model: str | None = None
    firmware_version: str | None = None
    wifi_ssid: str | None = None
    room: str | None = None
    attributes: dict[str, Any] = field(default_factory=dict)

    def redacted(self) -> dict[str, Any]:
        """Diagnostics-safe view: serial masked, no sensitive attributes."""
        return {
            "device_id": mask_serial(self.device_id),
            "name": self.name,
            "calling_name": self.calling_name,
            "online": self.online,
            "model": self.model,
            "firmware_version": self.firmware_version,
            "wifi_ssid_present": bool(self.wifi_ssid),
            "room": self.room,
            "attribute_keys": sorted(self.attributes),
        }


def normalize_speaker(record: dict[str, Any]) -> Speaker | None:
    """Normalize one raw record; None when it has no usable serial."""
    out: dict[str, Any] = {}
    for key, value in record.items():
        name = _ALIASES.get(str(key), str(key))
        if is_sensitive_key(name):
            continue
        out[name] = sanitize(value)
    serial = str(out.get("device_id") or "").strip()
    if not serial:
        return None
    online = _to_bool(out.get("online")) if "online" in out else None

    def _text(key: str) -> str | None:
        value = out.get(key)
        return str(value) if value not in (None, "") else None

    return Speaker(
        device_id=serial,
        internal_id=out.get("id"),
        name=_text("name"),
        calling_name=_text("calling_name"),
        online=online,
        model=_text("model"),
        firmware_version=_text("firmware_version"),
        wifi_ssid=_text("wifi_ssid"),
        room=_text("room"),
        attributes=out,
    )


@dataclass
class DiscoveryResult:
    """Outcome of one discovery pass, with full redacted diagnostics."""

    speakers: dict[str, Speaker] = field(default_factory=dict)
    raw_count: int = 0
    rejected: Counter = field(default_factory=Counter)
    envelope_path: str | None = None
    pages_fetched: int = 0
    detail_failures: int = 0
    http_status: int | None = None
    # One entry per query variant tried (see api.async_discover_speakers):
    # {variant, http_status, envelope_path, raw, accepted, rejected}.
    attempts: list[dict[str, Any]] = field(default_factory=list)

    @property
    def accepted_count(self) -> int:
        return len(self.speakers)

    def diagnostic_summary(self) -> str:
        """One-line redacted diagnosis, safe for UI/log/diagnostics."""
        reasons = ", ".join(
            f"{reason}={count}" for reason, count in sorted(self.rejected.items())
        )
        summary = (
            f"http={self.http_status} pages={self.pages_fetched} "
            f"envelope={self.envelope_path or 'unknown'} "
            f"raw={self.raw_count} accepted={self.accepted_count} "
            f"rejected={sum(self.rejected.values())}"
            + (f" ({reasons})" if reasons else "")
            + f" detail_failures={self.detail_failures}"
        )
        if len(self.attempts) > 1:
            tried = "; ".join(
                f"{a['variant']}:raw={a['raw']}/accepted={a['accepted']}"
                for a in self.attempts
            )
            summary += f" attempts=[{tried}]"
        return summary

    def redacted(self) -> dict[str, Any]:
        return {
            "raw_count": self.raw_count,
            "accepted_count": self.accepted_count,
            "rejected": dict(sorted(self.rejected.items())),
            "envelope_path": self.envelope_path,
            "pages_fetched": self.pages_fetched,
            "detail_failures": self.detail_failures,
            "http_status": self.http_status,
            "attempts": self.attempts,
            "speakers": [s.redacted() for s in self.speakers.values()],
        }


class EnvelopeError(ValueError):
    """The device-list payload shape is not one we recognize."""


def extract_rows(payload: Any) -> tuple[list[Any], str]:
    """Find the device rows in a list payload.

    Returns (rows, envelope_path). Raises EnvelopeError when the payload
    shape is unrecognized, so a changed envelope is reported as a protocol
    problem instead of a silent empty list. A recognized-but-empty list
    returns ([], path).
    """
    if isinstance(payload, list):
        return payload, "$"
    if not isinstance(payload, dict):
        raise EnvelopeError(f"payload is {type(payload).__name__}, not an object")
    # Single-device object at the top level.
    if any(k in payload for k in ("device_id", "deviceId", "serial", "serialNumber")):
        return [payload], "$"
    queue: list[tuple[Any, str]] = [(payload, "$")]
    seen: set[int] = set()
    while queue:
        node, path = queue.pop(0)
        if id(node) in seen or not isinstance(node, dict):
            continue
        seen.add(id(node))
        for key in _LIST_KEYS:
            child = node.get(key)
            if isinstance(child, list):
                return child, f"{path}.{key}"
            if isinstance(child, dict):
                if any(
                    k in child
                    for k in ("device_id", "deviceId", "serial", "serialNumber")
                ):
                    return [child], f"{path}.{key}"
                queue.append((child, f"{path}.{key}"))
    raise EnvelopeError(
        "no device list found; top-level keys: "
        + ",".join(sorted(str(k) for k in payload)[:10])
    )


def parse_rows(
    rows: list[Any],
    result: DiscoveryResult,
    *,
    accept_unknown_types: bool = False,
) -> None:
    """Parse raw rows into result.speakers, counting every rejection.

    With accept_unknown_types (fallback query variants only), a record
    with a serial is accepted even when its type value is not a known
    speaker type; the type value stays in attributes for diagnosis. This
    distinguishes "cloud changed the type code" from "no devices".
    """
    for row in rows:
        result.raw_count += 1
        if not isinstance(row, dict):
            result.rejected["not_a_record"] += 1
            continue
        kind = row.get("type") or row.get("device_type")
        if (
            not accept_unknown_types
            and kind is not None
            and str(kind).strip().lower() not in _ACCEPTED_TYPES
        ):
            result.rejected[f"unsupported_type:{str(kind).strip().lower()[:24]}"] += 1
            continue
        speaker = normalize_speaker(row)
        if speaker is None:
            result.rejected["missing_serial"] += 1
            continue
        if speaker.device_id in result.speakers:
            result.rejected["duplicate_serial"] += 1
            continue
        result.speakers[speaker.device_id] = speaker


# ---------------------------------------------------------- field helpers
# Pure extraction helpers over a speaker's (sanitized) attributes, shared
# by every entity platform and unit-tested offline. Every helper returns
# None when the cloud did not provide the value -- never a fabricated
# default.

def attr(speaker: Speaker, key: str) -> Any:
    """Raw attribute value or None."""
    return speaker.attributes.get(key)


def attr_bool(speaker: Speaker, key: str) -> bool | None:
    value = speaker.attributes.get(key)
    return _to_bool(value) if value is not None else None


def attr_text(speaker: Speaker, key: str) -> str | None:
    value = speaker.attributes.get(key)
    if value in (None, "") or isinstance(value, (dict, list)):
        return None
    return str(value)


def volume_percent(speaker: Speaker) -> int | None:
    """Speaker volume as 0-100 percent, or None when unknown."""
    value = speaker.attributes.get("volume")
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return max(0, min(100, round(number)))


def _wifi_entries(speaker: Speaker) -> list[dict[str, Any]]:
    wifi = speaker.attributes.get("wifi")
    if isinstance(wifi, dict):
        return [wifi]
    if isinstance(wifi, list):
        return [entry for entry in wifi if isinstance(entry, dict)]
    return []


def _selected_wifi(speaker: Speaker) -> dict[str, Any] | None:
    entries = _wifi_entries(speaker)
    for entry in entries:
        if _to_bool(entry.get("connected")) is True:
            return entry
    return entries[0] if entries else None


def wifi_ssid(speaker: Speaker) -> str | None:
    if speaker.wifi_ssid:
        return speaker.wifi_ssid
    entry = _selected_wifi(speaker)
    if entry:
        for key in ("ssid", "name", "wifi_ssid"):
            if entry.get(key):
                return str(entry[key])
    return None


def wifi_connected(speaker: Speaker) -> bool | None:
    values = [
        _to_bool(entry.get("connected"))
        for entry in _wifi_entries(speaker)
        if "connected" in entry
    ]
    if any(value is True for value in values):
        return True
    if any(value is False for value in values):
        return False
    return None


def wifi_signal(speaker: Speaker) -> float | None:
    """Signal strength only when the wifi record really carries one."""
    entry = _selected_wifi(speaker)
    if not entry:
        return None
    for key in ("rssi", "signal", "signal_strength", "strength", "level"):
        try:
            return float(entry[key])
        except (KeyError, TypeError, ValueError):
            continue
    return None


def voice_code(speaker: Speaker) -> str | None:
    """Current TTS voice code (tts_voice may be a dict or a plain code)."""
    value = speaker.attributes.get("tts_voice")
    if isinstance(value, dict):
        for key in ("code", "id", "name"):
            if value.get(key):
                return str(value[key])
        return None
    return str(value) if value not in (None, "") else None


def _playback_dict(speaker: Speaker) -> dict[str, Any]:
    # Live push state (current_playback) wins over the REST record's
    # local_media_info, which lags and would mask real playback.
    for key in ("current_playback", "local_media_info"):
        value = speaker.attributes.get(key)
        if isinstance(value, dict) and value:
            return value
    return {}


_PLAYING_WORDS = {"play", "playing", "start", "started", "resume", "resumed"}
_PAUSED_WORDS = {"pause", "paused", "stop", "stopped"}


def playback_status(speaker: Speaker) -> str | None:
    """Normalized playback word: playing/paused/idle/... or None.

    The top-level numeric ``status`` field is device-active state, not
    playback, so it is deliberately not used here.
    """
    info = _playback_dict(speaker)
    raw = None
    for key in ("status", "state", "playback_status", "playbackStatus"):
        if info.get(key) not in (None, ""):
            raw = str(info[key]).strip().lower()
            break
    if raw is None:
        playing = _to_bool(info.get("playing")) if "playing" in info else None
        if playing is True:
            return "playing"
        if playing is False:
            return "paused"
        return None
    if raw in _PLAYING_WORDS:
        return "playing"
    if raw in _PAUSED_WORDS:
        return "paused"
    return raw


def media_metadata(speaker: Speaker) -> dict[str, Any]:
    """Title/artist/album/source/duration/position when really present."""
    info = _playback_dict(speaker)
    nested: dict[str, Any] = {}
    payload = info.get("payload")
    if isinstance(payload, dict):
        attrs = payload.get("playbackAttributes")
        if isinstance(attrs, dict):
            nested = attrs
    merged = {**nested, **info}

    def _first(*keys: str) -> Any:
        for key in keys:
            if merged.get(key) not in (None, ""):
                return merged[key]
        return None

    def _seconds(*keys: str) -> int | None:
        value = _first(*keys)
        try:
            number = float(value)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
        # Millisecond fields are named as such; plain fields are seconds.
        return round(number / 1000) if number > 100_000 else round(number)

    return {
        "title": _first("title", "name", "song_name", "track_name"),
        "artist": _first("artist", "artist_name", "singer"),
        "album": _first("album", "album_name"),
        "source": _first("source", "app_name", "provider"),
        "duration": _seconds("duration", "duration_ms", "length"),
        "position": _seconds(
            "position", "position_ms", "offset", "offsetInMilliseconds"
        ),
        "image_url": _first("image_url", "cover", "thumbnail", "avatar"),
    }
