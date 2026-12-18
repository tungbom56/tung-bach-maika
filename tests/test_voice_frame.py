"""0.7.1-alpha regression tests: real spoken commands reaching HA.

On 2026-12-18 a spoken "bật đèn phòng khách" never appeared in HA
while text Assist worked. These offline tests pin the fixes: frame
variants are accepted, a repeated session id / repeated sentence does
not suppress a new command, StartListening failures are retried on
the next poll instead of losing mirroring for the whole session, and
skipped commands are recorded so the result sensor explains itself.
No real cloud, no real Home Assistant.
"""

from __future__ import annotations

import asyncio
import importlib
import sys
import types
import unittest
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[1]
COMPONENT = REPO / "custom_components" / "maika_ai"

_pkg = types.ModuleType("maika_ai")
_pkg.__path__ = [str(COMPONENT)]
sys.modules.setdefault("maika_ai", _pkg)
coordinator_mod = importlib.import_module("maika_ai.coordinator")
models = importlib.import_module("maika_ai.models")

SERIAL = "MK100B-SERIAL-001"


class FakeClient:
    def __init__(self, fail_listening: int = 0) -> None:
        self.on_frame = None
        self.stream_connected = asyncio.Event()
        self.stream_connected.set()
        self.listening_calls: list[tuple[str, str]] = []
        self.fail_listening = fail_listening

    async def async_start_listening(self, serial: str, kind: str) -> None:
        self.listening_calls.append((serial, kind))
        if self.fail_listening > 0:
            self.fail_listening -= 1
            raise RuntimeError("cloud refused")


class FakeHass:
    def __init__(self) -> None:
        self.tasks: list = []
        self.bus = SimpleNamespace(async_fire=lambda *a: None)
        self.config = SimpleNamespace(internal_url="http://192.168.1.37:8123")
        self.states = SimpleNamespace(async_entity_ids=lambda domain: [])

    def async_create_task(self, coro):
        # Voice processing itself is covered by test_voice.py; only
        # listening-registration tasks are run here.
        if "start_listening" in coro.__qualname__:
            self.tasks.append(coro)
        else:
            coro.close()
        return None

    def run_tasks(self) -> None:
        tasks, self.tasks = self.tasks, []
        for coro in tasks:
            asyncio.run(coro)


def make_coordinator(client: FakeClient | None = None, options=None):
    entry = SimpleNamespace(
        options=options or {"voice_assist_enabled": True}, entry_id="entry-1"
    )
    coordinator = coordinator_mod.MaikaAiCoordinator(
        FakeHass(), entry, client or FakeClient(), 60
    )
    speaker = models.normalize_speaker(
        {
            "device_id": SERIAL,
            "type": "smart speaker",
            "name": "Loa phòng khách",
            "online": True,
            "volume": 50,
        }
    )
    assert speaker is not None
    coordinator.store.speakers = {SERIAL: speaker}
    coordinator.data = coordinator.store.speakers
    coordinator.async_update_listeners = lambda: None
    return coordinator


def voice_frame(text="bật đèn phòng khách", **header):
    return {
        "header": {
            "type": "speakerConversationResponse",
            "rawSpeech": text,
            **header,
        },
        "payload": {},
    }


class VoiceFrameTest(unittest.TestCase):
    def test_raw_speech_variant_and_casefold_type_accepted(self) -> None:
        coordinator = make_coordinator()
        coordinator._on_stream_frame(
            {
                "header": {
                    "type": "SpeakerConversationResponse",
                    "raw_speech": "bật đèn phòng khách",
                },
                "payload": {},
            }
        )
        self.assertEqual(
            coordinator.last_voice_command[SERIAL]["text"],
            "bật đèn phòng khách",
        )
        self.assertEqual(coordinator.voice_frames, 1)

    def test_payload_text_accepted(self) -> None:
        coordinator = make_coordinator()
        coordinator._on_stream_frame(
            {
                "header": {"type": "speakerConversationResponse"},
                "payload": {"rawSpeech": "tắt nhạc"},
            }
        )
        self.assertEqual(
            coordinator.last_voice_command[SERIAL]["text"], "tắt nhạc"
        )

    def test_repeated_session_id_does_not_suppress_new_command(self) -> None:
        coordinator = make_coordinator()
        coordinator._on_stream_frame(voice_frame("tắt nhạc", sessionId="s1"))
        coordinator._on_stream_frame(
            voice_frame("bật đèn phòng khách", sessionId="s1")
        )
        self.assertEqual(coordinator.voice_frames, 2)
        self.assertEqual(
            coordinator.last_voice_command[SERIAL]["text"],
            "bật đèn phòng khách",
        )

    def test_same_sentence_repeated_is_not_suppressed_by_frame_dedupe(
        self,
    ) -> None:
        coordinator = make_coordinator()
        coordinator._on_stream_frame(voice_frame())
        coordinator._on_stream_frame(voice_frame())
        self.assertEqual(coordinator.voice_frames, 2)

    def test_same_message_id_is_a_duplicate_mirror(self) -> None:
        coordinator = make_coordinator()
        coordinator._on_stream_frame(voice_frame(messageId="m1"))
        coordinator._on_stream_frame(voice_frame(messageId="m1"))
        self.assertEqual(coordinator.voice_frames, 1)


class ListeningRegistrationTest(unittest.TestCase):
    def test_failed_registration_retried_on_next_poll(self) -> None:
        client = FakeClient(fail_listening=2)
        coordinator = make_coordinator(client)
        coordinator._async_register_listening()
        coordinator.hass.run_tasks()
        self.assertEqual(coordinator.listening_failures, 2)
        self.assertEqual(coordinator._listening_done, set())
        # Next poll retries; now the cloud accepts.
        coordinator._async_register_listening()
        coordinator.hass.run_tasks()
        self.assertEqual(
            coordinator._listening_done,
            {(SERIAL, "conversation"), (SERIAL, "media_control")},
        )
        # Accepted registrations are not repeated.
        calls = len(client.listening_calls)
        coordinator._async_register_listening()
        coordinator.hass.run_tasks()
        self.assertEqual(len(client.listening_calls), calls)

    def test_handshake_resets_registration(self) -> None:
        client = FakeClient()
        coordinator = make_coordinator(client)
        coordinator._async_register_listening()
        coordinator.hass.run_tasks()
        self.assertEqual(len(coordinator._listening_done), 2)
        coordinator._on_stream_frame({"session_id": "new-session"})
        coordinator.hass.run_tasks()
        self.assertEqual(len(client.listening_calls), 4)
        self.assertEqual(len(coordinator._listening_done), 2)

    def test_stream_diagnostics_redacted(self) -> None:
        coordinator = make_coordinator()
        coordinator._on_stream_frame(voice_frame())
        diag = coordinator.stream_diagnostics()
        self.assertEqual(diag["voice_frames"], 1)
        self.assertTrue(diag["voice_assist_enabled"])
        self.assertNotIn(SERIAL, str(diag))
        self.assertNotIn("bật đèn", str(diag))


class SkippedResultRecordedTest(unittest.TestCase):
    def test_duplicate_skip_is_recorded(self) -> None:
        coordinator = make_coordinator()
        asyncio.run(
            coordinator.async_process_voice_text(
                SERIAL, "tăng âm lượng", source="speaker", feedback=False
            )
        )
        # FakeClient has no volume method; first call may fail inside,
        # but the guard has recorded the phrase either way.
        result = asyncio.run(
            coordinator.async_process_voice_text(
                SERIAL, "tăng âm lượng", source="speaker", feedback=False
            )
        )
        self.assertEqual(result["skipped"], "duplicate")
        self.assertEqual(
            coordinator.last_voice_result[SERIAL]["skipped"], "duplicate"
        )


if __name__ == "__main__":
    unittest.main()
