"""Phase 0 scaffold tests for Maika AI.

Stdlib-only: these tests must run without Home Assistant installed.
They verify packaging invariants, not device behaviour.
"""

from __future__ import annotations

import importlib.util
import json
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
COMPONENT = REPO / "custom_components" / "maika_ai"


def load_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as handle:
        return json.load(handle)


def key_paths(node: object, prefix: str = "") -> set[str]:
    if not isinstance(node, dict):
        return {prefix}
    paths: set[str] = set()
    for key, value in node.items():
        child = f"{prefix}.{key}" if prefix else key
        paths |= key_paths(value, child)
    return paths


class ScaffoldTest(unittest.TestCase):
    def test_manifest_matches_domain_and_version(self) -> None:
        manifest = load_json(COMPONENT / "manifest.json")
        self.assertEqual(manifest["domain"], "maika_ai")
        self.assertEqual(manifest["version"], "0.8.0-beta.1")
        self.assertTrue(manifest["config_flow"])

    def test_hacs_name(self) -> None:
        hacs = load_json(REPO / "hacs.json")
        self.assertEqual(hacs["name"], "Maika AI")

    def test_translation_key_parity(self) -> None:
        strings = key_paths(load_json(COMPONENT / "strings.json"))
        for lang in ("vi", "en"):
            translated = key_paths(
                load_json(COMPONENT / "translations" / f"{lang}.json")
            )
            self.assertEqual(strings, translated, lang)

    def test_const_loads_without_home_assistant(self) -> None:
        spec = importlib.util.spec_from_file_location(
            "maika_ai_const", COMPONENT / "const.py"
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.DOMAIN, "maika_ai")
        self.assertEqual(module.VERSION, "0.8.0-beta.1")
        self.assertEqual(
            module.PLATFORMS,
            ["media_player", "binary_sensor", "sensor", "switch",
             "select", "number", "text", "button"],
        )

    def test_services_declared_have_handlers(self) -> None:
        # Phase 3: speak/chime are declared only together with handlers.
        text = (COMPONENT / "services.yaml").read_text(encoding="utf-8")
        declared = [
            line[:-1]
            for line in text.splitlines()
            if line and not line.startswith((" ", "#")) and line.endswith(":")
        ]
        self.assertEqual(declared, ["speak", "chime", "process_voice_text"])
        handlers = (COMPONENT / "services.py").read_text(encoding="utf-8")
        self.assertIn('SERVICE_SPEAK = "speak"', handlers)
        self.assertIn('SERVICE_CHIME = "chime"', handlers)


if __name__ == "__main__":
    unittest.main()
