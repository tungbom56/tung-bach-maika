"""0.5.1 cast diagnosis regression tests (offline, mock only).

Real-speaker evidence 2026-12-17/18: chime/TTS/public MP3 cast sent
without error but never confirmed. Fixes pinned here: CommandHandOver
outer header exactly matches both reference implementations (no
dialogRequestId), push-stream frame parsing, and live-state merging
that survives REST polls.
"""

from __future__ import annotations

import asyncio
import base64
import importlib
import json
import sys
import types
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
COMPONENT = REPO / "custom_components" / "maika_ai"

_pkg = types.ModuleType("maika_ai")
_pkg.__path__ = [str(COMPONENT)]
sys.modules.setdefault("maika_ai", _pkg)
api = importlib.import_module("maika_ai.api")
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


def command_meta(session: FakeSession) -> dict:
    call = [c for c in session.calls if c["url"].endswith("/stream")][-1]
    return json.loads(base64.b64decode(call["headers"]["meta"]).decode())


class CastEnvelopeExactKeysTest(unittest.TestCase):
    def test_outer_header_has_no_dialog_request_id(self) -> None:
        session = FakeSession()
        client = api.MaikaClient(session, "0900000000", "fake-pass", "client-1")
        asyncio.run(
            client.async_cast_media(
                SERIAL,
                "https://www.soundhelix.com/examples/mp3/SoundHelix-Song-1.mp3",
                title="SoundHelix",
            )
        )
        event = command_meta(session)["event"]
        self.assertEqual(
            set(event["header"]), {"messageId", "name", "namespace"}
        )
        self.assertEqual(event["header"]["name"], "CommandHandOver")
        self.assertEqual(event["header"]["namespace"], "SystemControl")
        payload = event["payload"]
        self.assertEqual(
            set(payload), {"fromDeviceId", "messageInfo", "toDeviceId"}
        )
        self.assertEqual(payload["toDeviceId"], [SERIAL])
        info = payload["messageInfo"]
        self.assertEqual(set(info), {"eventHeader", "mediaCard", "mediaOffset"})
        self.assertEqual(
            set(info["eventHeader"]),
            {"dialogRequestId", "messageId", "name", "namespace"},
        )
        self.assertEqual(
            set(info["mediaCard"]), {"format", "url", "type", "title"}
        )

    def test_regular_command_keeps_dialog_request_id(self) -> None:
        session = FakeSession()
        client = api.MaikaClient(session, "0900000000", "fake-pass", "client-1")
        asyncio.run(client.async_set_volume(SERIAL, 40))
        header = command_meta(session)["event"]["header"]
        self.assertIn("dialogRequestId", header)

    def test_start_listening_envelope(self) -> None:
        session = FakeSession()
        client = api.MaikaClient(session, "0900000000", "fake-pass", "client-1")
        asyncio.run(client.async_start_listening(SERIAL, "media_control"))
        event = command_meta(session)["event"]
        self.assertEqual(event["header"]["name"], "StartListening")
        self.assertEqual(event["header"]["namespace"], "Conversation")
        self.assertEqual(
            event["payload"], {"deviceId": SERIAL, "type": "media_control"}
        )


class StreamFrameTest(unittest.TestCase):
    def test_extract_frames_split_and_partial(self) -> None:
        frame = {"header": {"name": "DeviceInfo", "namespace": "ClientInformation"}}
        raw = "$START_JSON" + json.dumps(frame) + "$END_JSON"
        frames, rest = api.extract_frames(raw[:10])
        self.assertEqual(frames, [])
        frames, rest = api.extract_frames(raw[:10] + raw[10:] + "$START_JSON{")
        self.assertEqual(frames, [frame])
        self.assertEqual(rest, "$START_JSON{")

    def test_unwrap_and_find_device_payload(self) -> None:
        inner = {"header": {"name": "DeviceInfo"}, "payload": {"device": {"device_id": SERIAL, "volume": 40}}}
        self.assertEqual(api.unwrap_directive({"directive": inner}), inner)
        self.assertEqual(
            api.find_device_payload(inner["payload"])["device_id"], SERIAL
        )


def discovery_with(volume: int) -> models.DiscoveryResult:
    result = models.DiscoveryResult()
    speaker = models.normalize_speaker(
        {
            "device_id": SERIAL,
            "type": "smart speaker",
            "name": "Loa phòng khách",
            "online": True,
            "volume": volume,
            "local_media_info": {"status": "idle"},
        }
    )
    assert speaker is not None
    result.speakers[SERIAL] = speaker
    return result


class LiveMergeTest(unittest.TestCase):
    def test_live_playback_wins_and_survives_rest_poll(self) -> None:
        store = coordinator_mod.SpeakerStore()
        store.apply(discovery_with(80))
        store.apply_live(
            SERIAL,
            {
                "volume": 40,
                "current_playback": {
                    "status": "start",
                    "payload": {
                        "playbackAttributes": {
                            "url": "https://example.com/a.mp3",
                            "title": "A",
                        }
                    },
                },
            },
        )
        speaker = store.speakers[SERIAL]
        self.assertEqual(models.playback_status(speaker), "playing")
        self.assertEqual(models.volume_percent(speaker), 40)
        # A later REST poll with the stale record must not erase live state.
        store.apply(discovery_with(80))
        speaker = store.speakers[SERIAL]
        self.assertEqual(models.playback_status(speaker), "playing")
        self.assertEqual(models.volume_percent(speaker), 40)

    def test_live_unknown_serial_ignored(self) -> None:
        store = coordinator_mod.SpeakerStore()
        store.apply(discovery_with(50))
        self.assertIsNone(store.apply_live("UNKNOWN", {"volume": 10}))


if __name__ == "__main__":
    unittest.main()
