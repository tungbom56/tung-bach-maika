"""GĐ02 core-stability tests (offline, mock only).

Pins: bounded exponential backoff, 401 handling that never erases a
newer token, interruptible stream backoff sleep, live-state pruning
for offline/vanished speakers, and coordinator background-task
lifecycle (tracked, debounced, cancelled on unload).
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
api = importlib.import_module("maika_ai.api")
coordinator_mod = importlib.import_module("maika_ai.coordinator")
models = importlib.import_module("maika_ai.models")

SERIAL = "MK100B-SERIAL-001"


def discovery(online: bool = True, serial: str = SERIAL) -> models.DiscoveryResult:
    result = models.DiscoveryResult()
    speaker = models.normalize_speaker(
        {
            "device_id": serial,
            "type": "smart speaker",
            "name": "Loa phòng khách",
            "online": online,
            "volume": 50,
            "local_media_info": {"status": "idle"},
        }
    )
    assert speaker is not None
    result.speakers[serial] = speaker
    return result


class BackoffTest(unittest.TestCase):
    def test_exponential_and_capped(self) -> None:
        self.assertEqual(
            [api.retry_delay(i) for i in range(7)],
            [1.0, 2.0, 4.0, 8.0, 16.0, 30.0, 30.0],
        )


class AuthRaceTest(unittest.TestCase):
    def test_drop_auth_keeps_newer_token(self) -> None:
        client = api.MaikaClient(object(), "0900000000", "fake-pass", "client-1")
        client._token = "new-token"
        client._drop_auth("stale-token")
        self.assertEqual(client._token, "new-token")
        client._drop_auth("new-token")
        self.assertIsNone(client._token)


class StreamSleepTest(unittest.IsolatedAsyncioTestCase):
    async def test_stop_cuts_backoff_sleep_short(self) -> None:
        slept: list[float] = []

        async def fake_sleep(seconds: float) -> None:
            slept.append(seconds)
            client.stop()

        client = api.MaikaClient(
            object(), "0900000000", "fake-pass", "client-1", sleep=fake_sleep
        )
        await client._sleep_interruptible(60.0)
        self.assertEqual(slept, [0.5])


class LivePruneTest(unittest.TestCase):
    def _store_playing(self) -> coordinator_mod.SpeakerStore:
        store = coordinator_mod.SpeakerStore()
        store.apply(discovery())
        store.apply_live(
            SERIAL,
            {
                "volume": 40,
                "current_playback": {
                    "status": "start",
                    "payload": {"playbackAttributes": {"url": "https://x/a.mp3"}},
                },
            },
        )
        self.assertEqual(models.playback_status(store.speakers[SERIAL]), "playing")
        return store

    def test_offline_speaker_drops_live_playback(self) -> None:
        store = self._store_playing()
        store.apply(discovery(online=False))
        speaker = store.speakers[SERIAL]
        self.assertFalse(speaker.online)
        self.assertNotEqual(models.playback_status(speaker), "playing")
        self.assertNotIn(SERIAL, store._live)

    def test_vanished_speaker_caches_pruned(self) -> None:
        store = self._store_playing()
        store.patch(SERIAL, {"volume": 30})
        self.assertIn(SERIAL, store._pending_volume)
        store.apply(discovery(serial="OTHER-SERIAL"))
        self.assertNotIn(SERIAL, store._live)
        self.assertNotIn(SERIAL, store._pending_volume)


class FakeClient:
    def __init__(self) -> None:
        self.on_frame = None
        self.stream_connected = asyncio.Event()


class FakeHass:
    def __init__(self) -> None:
        self.bus = SimpleNamespace(async_fire=lambda *a: None)

    def async_create_task(self, coro):
        return asyncio.ensure_future(coro)


class TaskLifecycleTest(unittest.IsolatedAsyncioTestCase):
    def _coordinator(self):
        entry = SimpleNamespace(options={}, entry_id="entry-1")
        return coordinator_mod.MaikaAiCoordinator(
            FakeHass(), entry, FakeClient(), 60
        )

    async def test_spawned_tasks_cancelled_on_shutdown(self) -> None:
        coordinator = self._coordinator()
        started = asyncio.Event()

        async def forever() -> None:
            started.set()
            await asyncio.sleep(3600)

        task = coordinator._spawn(forever())
        await started.wait()
        self.assertIn(task, coordinator._background_tasks)
        await coordinator.async_cancel_background_tasks()
        self.assertTrue(task.cancelled())
        self.assertEqual(coordinator._background_tasks, set())
        # Nothing new spawns after shutdown (unload).
        self.assertIsNone(coordinator._spawn(forever()))

    async def test_volume_verify_debounced(self) -> None:
        coordinator = self._coordinator()
        coordinator.store.apply(discovery())
        coordinator.patch_speaker(SERIAL, {"volume": 30})
        first = coordinator._verify_volume_task
        coordinator.patch_speaker(SERIAL, {"volume": 40})
        coordinator.patch_speaker(SERIAL, {"volume": 50})
        self.assertIs(coordinator._verify_volume_task, first)
        await coordinator.async_cancel_background_tasks()


if __name__ == "__main__":
    unittest.main()
