"""Gate 2 regression tests (real HA observation 2026-12-17 23:22).

Observed: set volume 30% showed 30%, then a poll overwrote it back to
the cloud record's stale 50%; mute flag and volume disagreed. The REST
record does not reflect SetVolume promptly (live state is push-stream
in the protocol research), so the store holds a commanded volume for a
grace window, then accepts the cloud value if never confirmed.
"""

from __future__ import annotations

import importlib
import sys
import types
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
COMPONENT = REPO / "custom_components" / "maika_ai"

_pkg = types.ModuleType("maika_ai")
_pkg.__path__ = [str(COMPONENT)]
sys.modules.setdefault("maika_ai", _pkg)
models = importlib.import_module("maika_ai.models")
coordinator = importlib.import_module("maika_ai.coordinator")

SERIAL = "MK100B-SERIAL-001"


def result(volume: int):
    res = models.DiscoveryResult(http_status=200, envelope_path="$.data")
    models.parse_rows(
        [
            {
                "id": 7,
                "device_id": SERIAL,
                "calling_name": "Loa phòng khách",
                "type": "smart speaker",
                "online": True,
                "volume": volume,
                "mute": True,  # microphone mute: must not drive output mute
            }
        ],
        res,
    )
    return res


class PendingVolumeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = [1000.0]
        self.store = coordinator.SpeakerStore(now_fn=lambda: self.clock[0])
        self.store.apply(result(50))

    def test_stale_poll_does_not_overwrite_commanded_volume(self) -> None:
        self.store.patch(SERIAL, {"volume": 30, "_output_muted": False})
        speakers = self.store.apply(result(50))  # stale REST record
        self.assertEqual(models.volume_percent(speakers[SERIAL]), 30)
        self.assertFalse(models.attr_bool(speakers[SERIAL], "_output_muted"))
        self.assertIsNotNone(self.store.pending_volume(SERIAL))

    def test_cloud_confirmation_clears_pending(self) -> None:
        self.store.patch(SERIAL, {"volume": 30, "_output_muted": False})
        speakers = self.store.apply(result(30))
        self.assertEqual(models.volume_percent(speakers[SERIAL]), 30)
        self.assertIsNone(self.store.pending_volume(SERIAL))

    def test_unconfirmed_volume_expires_to_cloud_truth(self) -> None:
        self.store.patch(SERIAL, {"volume": 30, "_output_muted": False})
        self.clock[0] += coordinator.PENDING_VOLUME_GRACE_SECONDS + 1
        speakers = self.store.apply(result(50))
        self.assertEqual(models.volume_percent(speakers[SERIAL]), 50)
        self.assertIsNone(self.store.pending_volume(SERIAL))

    def test_mute_unmute_flag_consistent(self) -> None:
        muted = self.store.patch(SERIAL, {"volume": 0, "_output_muted": True})
        assert muted is not None
        self.assertEqual(models.volume_percent(muted), 0)
        self.assertTrue(models.attr_bool(muted, "_output_muted"))
        # stale poll at 50 must not resurrect volume or clear mute
        speakers = self.store.apply(result(50))
        self.assertEqual(models.volume_percent(speakers[SERIAL]), 0)
        self.assertTrue(models.attr_bool(speakers[SERIAL], "_output_muted"))
        restored = self.store.patch(SERIAL, {"volume": 30, "_output_muted": False})
        assert restored is not None
        self.assertEqual(models.volume_percent(restored), 30)
        self.assertFalse(models.attr_bool(restored, "_output_muted"))

    def test_microphone_mute_is_not_output_mute(self) -> None:
        speaker = self.store.speakers[SERIAL]
        self.assertTrue(models.attr_bool(speaker, "mute"))  # mic muted
        self.assertIsNone(models.attr_bool(speaker, "_output_muted"))
        self.assertEqual(models.volume_percent(speaker), 50)


if __name__ == "__main__":
    unittest.main()
