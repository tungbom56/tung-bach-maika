"""Phase 2 offline tests: mock HTTP only, no real cloud, no credentials.

Covers the Gate 1 lesson (real speaker type is "smart speaker"), the
sensitive-key filter (real records carry sip_password), entity value
mapping over the real attribute keys, control commands over the mock
command channel, and new-speaker entity registration logic.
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
COMPONENT = REPO / "custom_components" / "tung_bach_maika"

_pkg = types.ModuleType("tung_bach_maika")
_pkg.__path__ = [str(COMPONENT)]
sys.modules.setdefault("tung_bach_maika", _pkg)
api = importlib.import_module("tung_bach_maika.api")
models = importlib.import_module("tung_bach_maika.models")
coordinator = importlib.import_module("tung_bach_maika.coordinator")
const = importlib.import_module("tung_bach_maika.const")

LOGIN_OK = {"data": {"access_token": "fake-token", "id": 42, "expire_time": 86400}}

# Attribute keys mirror the real speaker record seen at Gate 1
# (2026-12-17, redacted diagnostics); values here are invented.
REAL_ROW = {
    "id": 7,
    "device_id": "MK100B-SERIAL-001",
    "name": "Loa phong khach",
    "calling_name": "Loa phòng khách",
    "type": "smart speaker",
    "online": True,
    "model": "MK100B",
    "manufacturer": "MAIKA",
    "firmware_version": "2.64",
    "firmware_update_status": "up_to_date",
    "volume": 45,
    "mute": False,
    "available_to_call": True,
    "is_favorite": False,
    "status": 1,
    "room": "Phòng khách",
    "address": "Nhà",
    "default_language": "vi",
    "tts_voice": {"code": "voice_a", "name": "Giọng A"},
    "wakeword_sensitivity_level": "medium",
    "wakeword_response_type": "wakeword_response_default",
    "wifi": [{"ssid": "HomeWifi", "connected": True, "rssi": -55}],
    "local_media_info": {"status": "playing", "title": "Bài hát", "artist": "Ca sĩ"},
    "activated_at": "2024-01-02T03:04:05Z",
    "warranty_expire_date": "2099-01-02T03:04:05Z",
    "sip_id": "sip-user",
    "sip_auth_user": "sip-auth",
    "sip_password": "sip-secret-value",
    "user_id": 42,
    "organization_code": "MAIKA",
}


class FakeResponse:
    def __init__(self, status: int, payload: object) -> None:
        self.status = status
        self._raw = (
            payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        )

    async def __aenter__(self) -> "FakeResponse":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def read(self) -> bytes:
        return self._raw


class FakeSession:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[dict] = []

    def _call(self, method, url, params=None, body=None, data=None, headers=None):
        call = {
            "method": method,
            "url": url,
            "params": params,
            "body": body,
            "data": data,
            "headers": headers or {},
        }
        self.calls.append(call)
        return self._handler(call)

    def get(self, url, params=None, headers=None):
        return self._call("GET", url, params=params, headers=headers)

    def post(self, url, json=None, data=None, headers=None):
        return self._call("POST", url, body=json, data=data, headers=headers)

    def put(self, url, json=None, headers=None):
        return self._call("PUT", url, body=json, headers=headers)


def make_client(handler):
    session = FakeSession(handler)
    client = api.MaikaClient(
        session,
        "0901234567",
        "fake-password",
        "client-1",
        session_id="session-1",
        sleep=lambda _s: asyncio.sleep(0),
    )
    return client, session


def cloud_handler(list_payload=None, *, stream_status=200, voices=None):
    def handler(call):
        url = call["url"]
        if "/v1/auth/" in url:
            return FakeResponse(200, LOGIN_OK)
        if url.endswith("/stream"):
            return FakeResponse(stream_status, {"status": True})
        if url.endswith("/v1/user/tts_speaker_voices"):
            return FakeResponse(200, {"data": voices or []})
        if url.rstrip("/").endswith("/v1/user-device"):
            return FakeResponse(200, list_payload or {"data": [REAL_ROW]})
        if "/v1/user-device/" in url:
            if call["method"] == "PUT":
                return FakeResponse(200, {"data": {}})
            return FakeResponse(200, {"data": REAL_ROW})
        raise AssertionError(f"unexpected url {url}")

    return handler


def decode_meta(call) -> dict:
    return json.loads(base64.b64decode(call["headers"]["meta"]).decode())


class DiscoverySmartSpeakerTest(unittest.IsolatedAsyncioTestCase):
    async def test_smart_speaker_accepted_in_first_variant(self) -> None:
        client, session = make_client(cloud_handler())
        result = await client.async_discover_speakers()
        self.assertEqual(result.accepted_count, 1)
        self.assertEqual(len(result.attempts), 1)
        self.assertEqual(result.attempts[0]["variant"], "type+organization")
        self.assertEqual(result.attempts[0]["accepted"], 1)

    async def test_sensitive_keys_never_survive_normalization(self) -> None:
        client, _ = make_client(cloud_handler())
        result = await client.async_discover_speakers()
        speaker = result.speakers["MK100B-SERIAL-001"]
        for key in speaker.attributes:
            self.assertFalse(models.is_sensitive_key(key), key)
        blob = json.dumps(result.redacted()) + json.dumps(speaker.attributes)
        self.assertNotIn("sip-secret-value", blob)
        self.assertNotIn("sip_password", blob)
        self.assertNotIn("sip_auth_user", blob)

    def test_sanitize_nested(self) -> None:
        cleaned = models.sanitize(
            {"a": {"access_token": "x", "keep": 1}, "b": [{"otp_code": "1"}]}
        )
        self.assertEqual(cleaned, {"a": {"keep": 1}, "b": [{}]})


class EntityMappingTest(unittest.TestCase):
    def setUp(self) -> None:
        speaker = models.normalize_speaker(REAL_ROW)
        assert speaker is not None
        self.speaker = speaker

    def test_identity_and_device_fields(self) -> None:
        self.assertEqual(self.speaker.calling_name, "Loa phòng khách")
        self.assertEqual(self.speaker.model, "MK100B")
        self.assertEqual(self.speaker.firmware_version, "2.64")
        self.assertTrue(self.speaker.online)

    def test_value_helpers(self) -> None:
        s = self.speaker
        self.assertEqual(models.volume_percent(s), 45)
        self.assertEqual(models.wifi_ssid(s), "HomeWifi")
        self.assertTrue(models.wifi_connected(s))
        self.assertEqual(models.wifi_signal(s), -55.0)
        self.assertEqual(models.voice_code(s), "voice_a")
        self.assertEqual(models.playback_status(s), "playing")
        self.assertEqual(models.media_metadata(s)["title"], "Bài hát")
        self.assertTrue(models.attr_bool(s, "available_to_call"))
        self.assertFalse(models.attr_bool(s, "mute"))

    def test_missing_fields_stay_unknown(self) -> None:
        speaker = models.normalize_speaker(
            {"device_id": "X1", "type": "smart speaker"}
        )
        assert speaker is not None
        self.assertIsNone(models.volume_percent(speaker))
        self.assertIsNone(models.wifi_ssid(speaker))
        self.assertIsNone(models.playback_status(speaker))
        self.assertIsNone(models.voice_code(speaker))

    def test_platforms_forwarded(self) -> None:
        self.assertEqual(
            const.PLATFORMS,
            ["media_player", "binary_sensor", "sensor", "switch",
             "select", "number", "text", "button"],
        )
        for platform in const.PLATFORMS:
            self.assertTrue((COMPONENT / f"{platform}.py").exists(), platform)
        self.assertTrue((COMPONENT / "entity.py").exists())


class CommandTest(unittest.IsolatedAsyncioTestCase):
    async def test_volume_and_playback_commands(self) -> None:
        client, session = make_client(cloud_handler())
        await client.async_set_volume("MK100B-SERIAL-001", 60)
        await client.async_playback("MK100B-SERIAL-001", "Pause")
        await client.async_playback("MK100B-SERIAL-001", "Resume")
        await client.async_playback("MK100B-SERIAL-001", "Next")
        await client.async_set_mic_mute("MK100B-SERIAL-001", True)
        stream_calls = [c for c in session.calls if c["url"].endswith("/stream")]
        self.assertEqual(len(stream_calls), 5)
        metas = [decode_meta(c) for c in stream_calls]
        headers = [m["event"]["header"] for m in metas]
        self.assertEqual(
            [(h["namespace"], h["name"]) for h in headers],
            [
                ("SystemControl", "SetVolume"),
                ("PlaybackController", "PauseCommandIssued"),
                ("PlaybackController", "ResumeCommandIssued"),
                ("PlaybackController", "NextCommandIssued"),
                ("Recording", "Mute"),
            ],
        )
        self.assertEqual(metas[0]["event"]["payload"]["volume"], 60)
        # Raw token header, never logged by the client.
        self.assertEqual(stream_calls[0]["headers"]["Authorization"], "fake-token")
        self.assertEqual(stream_calls[0]["data"], b"")

    async def test_command_401_relogins_once(self) -> None:
        state = {"stream": 0, "logins": 0}

        def handler(call):
            if "/v1/auth/" in call["url"]:
                state["logins"] += 1
                return FakeResponse(200, LOGIN_OK)
            state["stream"] += 1
            return FakeResponse(401 if state["stream"] == 1 else 200, {})

        client, _ = make_client(handler)
        await client.async_set_volume("S1", 10)
        self.assertEqual(state, {"stream": 2, "logins": 2})

    async def test_command_rejected_status_false(self) -> None:
        def handler(call):
            if "/v1/auth/" in call["url"]:
                return FakeResponse(200, LOGIN_OK)
            return FakeResponse(200, {"status": False})

        client, _ = make_client(handler)
        with self.assertRaises(api.MaikaConnectionError):
            await client.async_playback("S1", "Pause")

    async def test_update_speaker_allowlist(self) -> None:
        client, session = make_client(cloud_handler())
        await client.async_update_speaker(7, "MK100B-SERIAL-001", {"tts_voice": "v2"})
        put = [c for c in session.calls if c["method"] == "PUT"][0]
        self.assertEqual(put["body"]["tts_voice"], "v2")
        self.assertEqual(put["body"]["device_id"], "MK100B-SERIAL-001")
        with self.assertRaises(ValueError):
            await client.async_update_speaker(7, "S1", {"sip_password": "x"})

    async def test_tts_voices(self) -> None:
        voices = [{"code": "voice_a"}, {"code": "voice_b"}]
        client, _ = make_client(cloud_handler(voices=voices))
        self.assertEqual(await client.async_get_tts_voices(), voices)


class NewSpeakerEntityTest(unittest.TestCase):
    def _result(self, rows):
        result = models.DiscoveryResult(http_status=200, envelope_path="$.data")
        models.parse_rows(rows, result)
        return result

    def test_new_speaker_callback_and_patch(self) -> None:
        store = coordinator.SpeakerStore()
        added: list[str] = []
        known: set[str] = set()

        def on_new(speakers):
            for speaker in speakers:
                if speaker.device_id not in known:
                    known.add(speaker.device_id)
                    added.append(speaker.device_id)

        store.add_new_speaker_callback(on_new)
        store.apply(self._result([REAL_ROW]))
        other = {**REAL_ROW, "id": 8, "device_id": "MK100B-SERIAL-002"}
        store.apply(self._result([REAL_ROW, other]))
        store.apply(self._result([REAL_ROW, other]))  # no duplicates
        self.assertEqual(added, ["MK100B-SERIAL-001", "MK100B-SERIAL-002"])

        patched = store.patch("MK100B-SERIAL-001", {"volume": 70, "mute": True})
        assert patched is not None
        self.assertEqual(models.volume_percent(patched), 70)
        self.assertTrue(models.attr_bool(patched, "mute"))
        self.assertEqual(patched.calling_name, "Loa phòng khách")


if __name__ == "__main__":
    unittest.main()
