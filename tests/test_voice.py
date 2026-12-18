"""0.6.0-alpha voice-to-Assist tests (offline, mock only).

Covers keyword filtering, duplicate/echo guards, transparent local
music/volume rules, Assist success/failure interpretation, feedback
chime/TTS selection and the opt-in default (disabled = no processing
of mirrored speaker speech). No real cloud, no real Home Assistant.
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
voice = importlib.import_module("maika_ai.voice")
coordinator_mod = importlib.import_module("maika_ai.coordinator")
models = importlib.import_module("maika_ai.models")

SERIAL = "MK100B-SERIAL-001"


class KeywordAndRuleTest(unittest.TestCase):
    def test_no_keyword_passes_through(self) -> None:
        self.assertEqual(voice.strip_keyword("Bật đèn phòng khách", ""), "Bật đèn phòng khách")

    def test_keyword_required_and_stripped(self) -> None:
        self.assertIsNone(voice.strip_keyword("Bật đèn phòng khách", "nhà ơi"))
        self.assertEqual(
            voice.strip_keyword("Nhà ơi, bật đèn phòng khách", "nhà ơi"),
            "bật đèn phòng khách",
        )
        # Diacritic-insensitive matching.
        self.assertEqual(
            voice.strip_keyword("nha oi tat quat", "nhà ơi"), "tat quat"
        )

    def test_local_music_rules(self) -> None:
        self.assertEqual(voice.parse_local_rule("mở nhạc").kind, "resume")
        self.assertEqual(voice.parse_local_rule("tạm dừng nhạc").kind, "pause")
        self.assertEqual(voice.parse_local_rule("bài tiếp theo").kind, "next")
        self.assertEqual(voice.parse_local_rule("bài trước").kind, "previous")

    def test_local_volume_rules(self) -> None:
        self.assertEqual(voice.parse_local_rule("tăng âm lượng").kind, "volume_up")
        self.assertEqual(voice.parse_local_rule("giảm âm lượng").kind, "volume_down")
        action = voice.parse_local_rule("đặt âm lượng 50 phần trăm")
        self.assertEqual((action.kind, action.value), ("volume_set", 50))
        action = voice.parse_local_rule("tăng âm lượng lên 70")
        self.assertEqual((action.kind, action.value), ("volume_set", 70))
        action = voice.parse_local_rule("tăng âm lượng thêm 20")
        self.assertEqual((action.kind, action.value), ("volume_up", 20))

    def test_device_commands_are_not_local_rules(self) -> None:
        self.assertIsNone(voice.parse_local_rule("bật đèn phòng khách"))
        self.assertIsNone(voice.parse_local_rule("tắt máy lạnh"))
        self.assertIsNone(voice.parse_local_rule("mở cửa cuốn"))


class GuardTest(unittest.TestCase):
    def test_duplicate_within_window_ignored(self) -> None:
        clock = [100.0]
        guard = voice.VoiceGuard(now_fn=lambda: clock[0])
        self.assertIsNone(guard.check(SERIAL, "bật đèn"))
        self.assertEqual(guard.check(SERIAL, "Bật đèn!"), "duplicate")
        clock[0] += voice.DEDUPE_WINDOW_SECONDS + 1
        self.assertIsNone(guard.check(SERIAL, "bật đèn"))

    def test_echo_of_own_feedback_ignored(self) -> None:
        clock = [100.0]
        guard = voice.VoiceGuard(now_fn=lambda: clock[0])
        guard.note_spoken(SERIAL, "Đã bật đèn phòng khách")
        self.assertEqual(guard.check(SERIAL, "đã bật đèn phòng khách"), "echo")
        clock[0] += voice.ECHO_WINDOW_SECONDS + 1
        self.assertIsNone(guard.check(SERIAL, "đã bật đèn phòng khách"))


class AssistInterpretationTest(unittest.TestCase):
    def test_success_types_only(self) -> None:
        self.assertTrue(voice.assist_succeeded("action_done"))
        self.assertTrue(voice.assist_succeeded(SimpleNamespace(value="query_answer")))
        self.assertFalse(voice.assist_succeeded("error"))
        self.assertFalse(voice.assist_succeeded(None))

    def test_speech_extraction(self) -> None:
        response = SimpleNamespace(
            speech={"plain": {"speech": "Đã bật đèn", "extra_data": None}}
        )
        self.assertEqual(voice.assist_speech(response), "Đã bật đèn")
        self.assertEqual(voice.assist_speech(SimpleNamespace(speech={})), "")


class FakeClient:
    def __init__(self) -> None:
        self.on_frame = None
        self.stream_connected = asyncio.Event()
        self.volumes: list[tuple[str, int]] = []
        self.playback: list[tuple[str, str]] = []

    async def async_set_volume(self, serial: str, volume: int) -> None:
        self.volumes.append((serial, volume))

    async def async_playback(self, serial: str, command: str) -> None:
        self.playback.append((serial, command))

    async def async_request_device_info(self, serial: str) -> None:
        return None


class FakeBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def async_fire(self, event: str, data: dict) -> None:
        self.events.append((event, data))


class FakeServices:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    async def async_call(self, domain, service, data, blocking=False):
        self.calls.append((domain, service, data))


class FakeHass:
    def __init__(self) -> None:
        self.bus = FakeBus()
        self.services = FakeServices()
        self.config = SimpleNamespace(internal_url="http://192.168.1.37:8123")
        self.states = SimpleNamespace(async_entity_ids=lambda domain: ["tts.wyoming"])

    def async_create_task(self, coro):
        coro.close()
        return None


def make_coordinator(options: dict | None = None):
    entry = SimpleNamespace(options=options or {}, entry_id="entry-1")
    coordinator = coordinator_mod.MaikaAiCoordinator(
        FakeHass(), entry, FakeClient(), 60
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
    return coordinator


def install_fake_assist(response_type: str, speech: str = "") -> list[dict]:
    calls: list[dict] = []

    async def async_converse(hass, text, conversation_id, context, language=None, agent_id=None):
        calls.append(
            {"text": text, "conversation_id": conversation_id,
             "language": language, "agent_id": agent_id}
        )
        return SimpleNamespace(
            conversation_id="conv-1",
            response=SimpleNamespace(
                response_type=SimpleNamespace(value=response_type),
                speech={"plain": {"speech": speech}} if speech else {},
            ),
        )

    ha = types.ModuleType("homeassistant")
    components = types.ModuleType("homeassistant.components")
    conversation = types.ModuleType("homeassistant.components.conversation")
    conversation.async_converse = async_converse
    core = types.ModuleType("homeassistant.core")
    core.Context = object
    components.conversation = conversation
    ha.components = components
    ha.core = core
    sys.modules.update(
        {
            "homeassistant": ha,
            "homeassistant.components": components,
            "homeassistant.components.conversation": conversation,
            "homeassistant.core": core,
        }
    )
    return calls


class CoordinatorVoiceTest(unittest.TestCase):
    def test_disabled_by_default_ignores_speaker_speech(self) -> None:
        coordinator = make_coordinator()
        self.assertFalse(coordinator.voice_assist_enabled)
        result = asyncio.run(
            coordinator.async_process_voice_text(
                SERIAL, "bật đèn phòng khách", source="speaker"
            )
        )
        self.assertEqual(result["skipped"], "disabled")
        self.assertFalse(result["success"])

    def test_test_source_works_while_disabled_local_volume(self) -> None:
        coordinator = make_coordinator()
        result = asyncio.run(
            coordinator.async_process_voice_text(
                SERIAL, "tăng âm lượng", source="test", feedback=False
            )
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["handled_by"], "local_rule")
        self.assertEqual(coordinator.client.volumes, [(SERIAL, 60)])

    def test_local_pause_rule(self) -> None:
        coordinator = make_coordinator({"voice_assist_enabled": True})
        result = asyncio.run(
            coordinator.async_process_voice_text(
                SERIAL, "tạm dừng nhạc", source="speaker", feedback=False
            )
        )
        self.assertTrue(result["success"])
        self.assertEqual(coordinator.client.playback, [(SERIAL, "Pause")])

    def test_assist_success_and_conversation_id_kept(self) -> None:
        calls = install_fake_assist("action_done", "Đã bật đèn phòng khách")
        coordinator = make_coordinator(
            {"voice_assist_enabled": True, "voice_agent_id": "agent-1"}
        )
        result = asyncio.run(
            coordinator.async_process_voice_text(
                SERIAL, "bật đèn phòng khách", source="speaker", feedback=False
            )
        )
        self.assertTrue(result["success"])
        self.assertEqual(result["handled_by"], "assist")
        self.assertEqual(calls[0]["language"], "vi")
        self.assertEqual(calls[0]["agent_id"], "agent-1")
        asyncio.run(
            coordinator.async_process_voice_text(
                SERIAL, "tắt đèn phòng khách", source="speaker", feedback=False
            )
        )
        self.assertEqual(calls[1]["conversation_id"], "conv-1")

    def test_assist_failure_not_success(self) -> None:
        install_fake_assist("error", "")
        coordinator = make_coordinator({"voice_assist_enabled": True})
        result = asyncio.run(
            coordinator.async_process_voice_text(
                SERIAL, "làm điều không thể", source="speaker", feedback=False
            )
        )
        self.assertFalse(result["success"])
        self.assertEqual(result["handled_by"], "assist")

    def test_keyword_filter_blocks_without_keyword(self) -> None:
        calls = install_fake_assist("action_done")
        coordinator = make_coordinator(
            {"voice_assist_enabled": True, "voice_keyword": "nhà ơi"}
        )
        result = asyncio.run(
            coordinator.async_process_voice_text(
                SERIAL, "bật đèn", source="speaker", feedback=False
            )
        )
        self.assertEqual(result["skipped"], "keyword")
        self.assertEqual(calls, [])

    def test_feedback_chime_success_and_failure(self) -> None:
        install_fake_assist("action_done", "Đã bật đèn")
        coordinator = make_coordinator(
            {"voice_assist_enabled": True, "voice_feedback": "chime"}
        )
        coordinator.media_base_url = "http://192.168.1.37:8123"
        casts: list[str] = []

        async def fake_cast(serial, url, title=None):
            casts.append(url)

        coordinator.async_cast = fake_cast
        asyncio.run(
            coordinator.async_process_voice_text(
                SERIAL, "bật đèn phòng khách", source="speaker"
            )
        )
        self.assertTrue(casts and casts[0].endswith("chime_success.wav"))

        install_fake_assist("error", "")
        asyncio.run(
            coordinator.async_process_voice_text(
                SERIAL, "lệnh lạ", source="speaker"
            )
        )
        self.assertTrue(casts[-1].endswith("chime_failure.wav"))

    def test_feedback_tts_registers_echo_guard(self) -> None:
        install_fake_assist("action_done", "Đã bật đèn phòng khách")
        coordinator = make_coordinator(
            {"voice_assist_enabled": True, "voice_feedback": "tts"}
        )
        coordinator.tts_entity_id = "tts.wyoming"
        coordinator._media_player_entity_id = lambda serial: "media_player.loa"
        asyncio.run(
            coordinator.async_process_voice_text(
                SERIAL, "bật đèn phòng khách", source="speaker"
            )
        )
        self.assertEqual(len(coordinator.hass.services.calls), 1)
        # The mirrored echo of our own feedback must be ignored.
        result = asyncio.run(
            coordinator.async_process_voice_text(
                SERIAL, "Đã bật đèn phòng khách", source="speaker"
            )
        )
        self.assertEqual(result["skipped"], "echo")


if __name__ == "__main__":
    unittest.main()
