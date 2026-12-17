"""Phase 3 offline tests: cast envelope, URL rules, chime, announce queue.

Mock HTTP only, no real cloud, no credentials, no speaker. Cast/TTS
are IMPLEMENTED but unverified on the real speaker until Gate 3.
"""

from __future__ import annotations

import asyncio
import base64
import importlib
import json
import sys
import types
import unittest
import wave
import io
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
COMPONENT = REPO / "custom_components" / "maika_ai"

_pkg = types.ModuleType("maika_ai")
_pkg.__path__ = [str(COMPONENT)]
sys.modules.setdefault("maika_ai", _pkg)
api = importlib.import_module("maika_ai.api")
audio = importlib.import_module("maika_ai.audio")
coordinator_mod = importlib.import_module("maika_ai.coordinator")
models = importlib.import_module("maika_ai.models")

LOGIN_OK = {"data": {"access_token": "fake-token", "id": 42, "expire_time": 86400}}
SERIAL = "MK100B-SERIAL-001"


class FakeResponse:
    def __init__(self, status: int, payload: object) -> None:
        self.status = status
        self._raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()

    async def __aenter__(self) -> "FakeResponse":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def read(self) -> bytes:
        return self._raw


class FakeSession:
    """Records requests; login OK, commands OK."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def _record(self, method: str, url: str, **kwargs: object) -> FakeResponse:
        self.calls.append({"method": method, "url": url, **kwargs})
        if "/v1/auth/" in url:
            return FakeResponse(200, LOGIN_OK)
        return FakeResponse(200, {"status": True})

    def get(self, url: str, **kwargs: object) -> FakeResponse:
        return self._record("GET", url, **kwargs)

    def post(self, url: str, **kwargs: object) -> FakeResponse:
        return self._record("POST", url, **kwargs)

    def put(self, url: str, **kwargs: object) -> FakeResponse:
        return self._record("PUT", url, **kwargs)


def make_client(session: FakeSession) -> api.MaikaClient:
    return api.MaikaClient(session, "0900000000", "fake-pass", "client-1")


def command_meta(session: FakeSession) -> dict:
    call = [c for c in session.calls if c["url"].endswith("/stream")][-1]
    return json.loads(base64.b64decode(call["headers"]["meta"]).decode())


class CastEnvelopeTest(unittest.TestCase):
    def test_cast_media_envelope(self) -> None:
        session = FakeSession()
        client = make_client(session)
        asyncio.run(
            client.async_cast_media(
                SERIAL, "http://192.168.1.37:8123/local/bai.mp3", title="Bài hát"
            )
        )
        event = command_meta(session)["event"]
        self.assertEqual(event["header"]["name"], "CommandHandOver")
        self.assertEqual(event["header"]["namespace"], "SystemControl")
        payload = event["payload"]
        self.assertEqual(payload["fromDeviceId"], "client-1")
        self.assertEqual(payload["toDeviceId"], [SERIAL])
        info = payload["messageInfo"]
        self.assertEqual(info["eventHeader"]["name"], "Play")
        self.assertEqual(info["eventHeader"]["namespace"], "AudioPlayer")
        self.assertEqual(info["mediaOffset"], 0)
        self.assertEqual(
            info["mediaCard"],
            {
                "format": "AUDIO_MPEG",
                "url": "http://192.168.1.37:8123/local/bai.mp3",
                "type": "audio",
                "title": "Bài hát",
            },
        )

    def test_cast_without_title_omits_title(self) -> None:
        session = FakeSession()
        client = make_client(session)
        asyncio.run(client.async_cast_media(SERIAL, "https://example.com/a.aac"))
        card = command_meta(session)["event"]["payload"]["messageInfo"]["mediaCard"]
        self.assertNotIn("title", card)


class CastUrlRulesTest(unittest.TestCase):
    def test_accepts_http_audio_and_streams(self) -> None:
        for url, kind in [
            ("https://example.com/song.mp3", "music"),
            ("http://192.168.1.10:8000/radio", "url"),
            ("https://example.com/tts.wav", "audio/wav"),
            ("https://example.com/a.aac", None),
        ]:
            self.assertEqual(audio.validate_cast_url(url, kind), url)

    def test_rejects_non_http_and_credentials_and_video(self) -> None:
        for url, kind in [
            ("file:///etc/passwd", "music"),
            ("media-source://tts/abc", "music"),
            ("https://user:pass@example.com/a.mp3", "music"),
            ("https://example.com/movie.mp4", "video"),
            ("not a url", "music"),
        ]:
            with self.assertRaises(audio.CastUrlError):
                audio.validate_cast_url(url, kind)

    def test_rewrite_only_ha_urls(self) -> None:
        base = "http://192.168.1.37:8123"
        self.assertEqual(
            audio.rewrite_ha_url(
                "http://homeassistant.local:8123/api/tts_proxy/x.mp3?authSig=1", base
            ),
            "http://192.168.1.37:8123/api/tts_proxy/x.mp3?authSig=1",
        )
        self.assertEqual(
            audio.rewrite_ha_url("http://localhost:8123/local/a.mp3", base),
            "http://192.168.1.37:8123/local/a.mp3",
        )
        # Third-party LAN/public URLs untouched.
        self.assertEqual(
            audio.rewrite_ha_url("http://192.168.1.10:8097/stream.mp3", base),
            "http://192.168.1.10:8097/stream.mp3",
        )
        self.assertEqual(
            audio.rewrite_ha_url("https://radio.example.com/live", base),
            "https://radio.example.com/live",
        )
        # No base configured -> unchanged; invalid base -> unchanged.
        self.assertEqual(
            audio.rewrite_ha_url("http://homeassistant.local:8123/x.mp3", ""),
            "http://homeassistant.local:8123/x.mp3",
        )
        self.assertEqual(audio.clean_origin("ftp://x"), "")
        self.assertEqual(audio.clean_origin("http://192.168.1.37:8123/"), base)


class ChimeTest(unittest.TestCase):
    def test_chime_wav_generated_and_shipped(self) -> None:
        for kind in audio.CHIME_KINDS:
            data = audio.chime_wav_bytes(kind)
            with wave.open(io.BytesIO(data), "rb") as wav:
                self.assertEqual(wav.getnchannels(), 1)
                self.assertGreater(wav.getnframes(), 1000)
            shipped = (COMPONENT / "assets" / f"chime_{kind}.wav").read_bytes()
            self.assertEqual(shipped, data)
        with self.assertRaises(ValueError):
            audio.chime_wav_bytes("unknown")


class FakeClient:
    def __init__(self) -> None:
        self.volumes: list[int] = []
        self.casts: list[tuple[str, str]] = []

    async def async_set_volume(self, serial: str, volume: int) -> None:
        self.volumes.append(volume)

    async def async_cast_media(self, serial: str, url: str, **kwargs: object) -> None:
        self.casts.append((serial, url))


def make_coordinator() -> coordinator_mod.MaikaAiCoordinator:
    entry = types.SimpleNamespace(options={}, entry_id="test")
    coord = coordinator_mod.MaikaAiCoordinator(None, entry, FakeClient(), 60)
    speaker = models.normalize_speaker(
        {
            "device_id": SERIAL,
            "type": "smart speaker",
            "online": True,
            "volume": 50,
            "calling_name": "Loa phòng khách",
        }
    )
    assert speaker is not None
    coord.store.speakers[SERIAL] = speaker
    return coord


class AnnounceQueueTest(unittest.TestCase):
    def test_announce_serializes_and_restores_volume(self) -> None:
        coord = make_coordinator()
        order: list[str] = []

        async def play(name: str) -> None:
            order.append(f"start-{name}")
            await asyncio.sleep(0.01)
            order.append(f"end-{name}")

        async def run() -> None:
            await asyncio.gather(
                coord.async_announce(
                    SERIAL, lambda: play("a"), volume=30, wait_seconds=0.01
                ),
                coord.async_announce(SERIAL, lambda: play("b")),
            )

        asyncio.run(run())
        # No overlap on the same speaker.
        self.assertEqual(order, ["start-a", "end-a", "start-b", "end-b"])
        # Announcement volume set, then previous 50 restored.
        self.assertEqual(coord.client.volumes, [30, 50])
        self.assertEqual(models.volume_percent(coord.store.speakers[SERIAL]), 50)

    def test_cast_patches_loading_not_playing(self) -> None:
        coord = make_coordinator()
        asyncio.run(coord.async_cast(SERIAL, "https://example.com/a.mp3", "Bài"))
        self.assertEqual(coord.client.casts, [(SERIAL, "https://example.com/a.mp3")])
        status = models.playback_status(coord.store.speakers[SERIAL])
        self.assertEqual(status, "loading")  # honest: not confirmed playing


if __name__ == "__main__":
    unittest.main()
