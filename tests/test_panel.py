"""0.7.1-alpha sidebar panel LOA MAIKA tests (offline only).

Stdlib-only: panel.py imports Home Assistant, so these tests check
the packaging contract by reading sources, like test_scaffold.py.
They do not claim the panel was verified on a real HA instance.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
COMPONENT = REPO / "custom_components" / "maika_ai"


class PanelTest(unittest.TestCase):
    def test_panel_files_exist(self) -> None:
        self.assertTrue((COMPONENT / "panel.py").is_file())
        self.assertTrue((COMPONENT / "frontend" / "maika-ai-panel.js").is_file())

    def test_sidebar_contract(self) -> None:
        src = (COMPONENT / "panel.py").read_text(encoding="utf-8")
        self.assertIn('PANEL_TITLE = "LOA MAIKA"', src)
        self.assertIn('PANEL_URL_PATH = "loa-maika"', src)
        self.assertIn("async_register_built_in_panel", src)
        self.assertIn("require_admin=False", src)
        # Idempotent re-registration on reload.
        self.assertIn("async_remove_panel", src)

    def test_panel_registered_in_setup(self) -> None:
        src = (COMPONENT / "__init__.py").read_text(encoding="utf-8")
        self.assertIn("await async_register_panel(hass)", src)

    def test_manifest_frontend_dependencies(self) -> None:
        manifest = json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], "0.8.0-beta.1")
        for dep in ("frontend", "http"):
            self.assertIn(dep, manifest["dependencies"])

    def test_frontend_uses_real_entities_only(self) -> None:
        js = (COMPONENT / "frontend" / "maika-ai-panel.js").read_text(encoding="utf-8")
        self.assertIn('reg.platform !== "maika_ai"', js)
        self.assertIn('customElements.define("maika-ai-panel"', js)
        # Honest empty state, no fake speaker.
        self.assertIn("Chưa thấy loa MAIKA nào", js)
        # Real services only.
        for svc in ("process_voice_text", "speak", "play_media", "volume_set"):
            self.assertIn(svc, js)
        # No external resources (LOCAL FIRST).
        self.assertNotIn("http://cdn", js)
        self.assertNotIn("https://cdn", js)
        # Wi-Fi row is honest when the cloud gives no SSID.
        self.assertIn("Chưa có dữ liệu từ MAIKA", js)
        self.assertIn("binary_sensor:wifi_connected", js)


if __name__ == "__main__":
    unittest.main()
