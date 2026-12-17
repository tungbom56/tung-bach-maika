"""Pure audio helpers for Maika AI Phase 3 (cast + TTS + chime).

No Home Assistant imports here so everything is unit-testable offline.

Cast protocol (observed in the Phase 0 audit of the two MIT reference
repositories, re-implemented independently): the cloud hands the audio
URL to the speaker via ``SystemControl/CommandHandOver`` wrapping an
``AudioPlayer/Play`` event whose ``mediaCard`` carries
``{format, url, type: "audio", title?}`` plus ``mediaOffset``. The
speaker then fetches the URL itself, so the URL must be reachable from
the speaker's network: public http(s) works, Home Assistant URLs must
point at a LAN address the speaker can reach (see ``rewrite_ha_url``).
Both reference implementations always declare ``AUDIO_MPEG``; the
speaker appears to sniff the real container, so MP3/AAC/WAV/OGG are
all handed over the same way. That is unverified on the real speaker
until Gate 3.
"""

from __future__ import annotations

import io
import math
import struct
import wave
from urllib.parse import urlsplit, urlunsplit

# Media types we accept for cast. Anything clearly not audio is
# rejected with a clear error instead of a silent no-op on the speaker.
AUDIO_MEDIA_TYPES = frozenset(
    {
        "music",
        "url",
        "audio",
        "announce",
        "tts",
        "podcast",
        "radio",
        "audio/mpeg",
        "audio/mp3",
        "audio/aac",
        "audio/x-aac",
        "audio/aacp",
        "audio/mp4",
        "audio/m4a",
        "audio/x-m4a",
        "audio/wav",
        "audio/wave",
        "audio/x-wav",
        "audio/vnd.wave",
        "audio/ogg",
        "audio/opus",
        "audio/flac",
        "audio/x-flac",
        "audio/mpegurl",
        "audio/x-mpegurl",
        "application/ogg",
        "application/octet-stream",
    }
)

# Hostnames that mean "this Home Assistant" but a LAN speaker usually
# cannot resolve/reach as-is.
_HA_LOCAL_HOSTS = frozenset(
    {
        "localhost",
        "127.0.0.1",
        "::1",
        "homeassistant",
        "homeassistant.local",
        "supervisor",
        "hassio",
    }
)

CHIME_KINDS = ("success", "failure")
# Self-generated tones (no third-party assets): success rises,
# failure falls. (frequency Hz, seconds) per note.
_CHIME_NOTES = {
    "success": ((880.0, 0.14), (1318.5, 0.22)),
    "failure": ((440.0, 0.16), (329.6, 0.26)),
}


class CastUrlError(ValueError):
    """The URL/media type cannot be cast to a MAIKA speaker."""


def clean_origin(value: str | None) -> str:
    """Return ``scheme://host[:port]`` for a configured base, else ''."""
    if not value:
        return ""
    try:
        parsed = urlsplit(str(value).strip())
    except ValueError:
        return ""
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return ""
    if parsed.username is not None or parsed.password is not None:
        return ""
    return urlunsplit((parsed.scheme.lower(), parsed.netloc, "", "", ""))


def validate_cast_url(url: str, media_type: str | None = None) -> str:
    """Validate a cast target; return it unchanged or raise CastUrlError."""
    if media_type:
        kind = str(media_type).strip().lower()
        if kind and kind not in AUDIO_MEDIA_TYPES and not kind.startswith("audio/"):
            raise CastUrlError(
                f"Loa MAIKA chỉ phát audio, không hỗ trợ media_type '{media_type}'"
            )
    try:
        parsed = urlsplit(str(url).strip())
    except ValueError as err:
        raise CastUrlError(f"URL không hợp lệ: {url!r}") from err
    if parsed.scheme.lower() not in ("http", "https") or not parsed.hostname:
        raise CastUrlError(
            "Loa MAIKA chỉ phát được URL http(s) mà loa tải trực tiếp được; "
            f"không hỗ trợ '{url}'"
        )
    if parsed.username is not None or parsed.password is not None:
        raise CastUrlError("URL chứa thông tin đăng nhập không được gửi tới loa")
    return str(url).strip()


def stream_format_for(url: str, media_type: str | None = None) -> str:
    """Protocol ``format`` value for the mediaCard.

    The observed protocol only ever uses AUDIO_MPEG, including for
    AAC/WAV/OGG in both reference implementations, so we declare the
    same and let the speaker sniff the container.
    """
    return "AUDIO_MPEG"


def rewrite_ha_url(
    url: str,
    media_base_url: str | None,
    *,
    internal_url: str | None = None,
    ha_port: int = 8123,
) -> str:
    """Point HA-hosted URLs at the configured speaker-reachable base.

    Only URLs that clearly belong to this Home Assistant (local host
    names, the configured internal host, or HA's own port) are
    rewritten; third-party LAN/public URLs are left untouched. Without
    a configured base the URL is returned as-is.
    """
    base = clean_origin(media_base_url)
    if not base:
        return url
    try:
        parsed = urlsplit(url)
        base_parts = urlsplit(base)
    except ValueError:
        return url
    host = (parsed.hostname or "").lower()
    if not host or host == (base_parts.hostname or "").lower():
        return url
    internal_host = ""
    if internal_url:
        try:
            internal_host = (urlsplit(internal_url).hostname or "").lower()
        except ValueError:
            internal_host = ""
    is_ha = (
        host in _HA_LOCAL_HOSTS
        or (internal_host and host == internal_host)
        or parsed.port == ha_port
    )
    if not is_ha:
        return url
    return urlunsplit(
        (base_parts.scheme, base_parts.netloc, parsed.path, parsed.query, "")
    )


def chime_wav_bytes(kind: str) -> bytes:
    """Generate a short confirmation chime as WAV bytes (own asset)."""
    if kind not in _CHIME_NOTES:
        raise ValueError(f"Unknown chime kind: {kind}")
    sample_rate = 16000
    frames = bytearray()
    for frequency, seconds in _CHIME_NOTES[kind]:
        count = int(sample_rate * seconds)
        for index in range(count):
            # Short fade in/out per note to avoid clicks.
            envelope = min(1.0, index / 400, (count - index) / 800)
            value = int(0.55 * envelope * 32767 * math.sin(
                2 * math.pi * frequency * index / sample_rate
            ))
            frames += struct.pack("<h", value)
        frames += b"\x00\x00" * int(sample_rate * 0.03)
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(bytes(frames))
    return buffer.getvalue()


def estimate_speech_seconds(message: str) -> float:
    """Rough TTS duration estimate for queueing/volume restore."""
    return max(2.0, min(120.0, len(message.strip()) / 12.0 + 1.0))
