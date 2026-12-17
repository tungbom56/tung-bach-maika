"""Regression tests for the 0.3.0-alpha translation-null incident.

On the real Home Assistant (2026-12-17) the integration failed to set
up: ``entity.media_player.media_player.name`` was ``null`` in
strings.json and both translations, and HA's translation loader
(``homeassistant/helpers/translation.py``) calls
``string.Formatter().parse(value)`` on every leaf, raising
``TypeError: expected str, got NoneType``. The config entry stayed
"not loaded" with no device/entities.

The media player is the device's main entity (``_attr_name = None``,
``has_entity_name = True``); it must not carry a translation name at
all. These tests pin that down offline, stdlib only.
"""

from __future__ import annotations

import ast
import json
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
COMPONENT = REPO / "custom_components" / "tung_bach_maika"
TRANSLATION_FILES = [
    COMPONENT / "strings.json",
    COMPONENT / "translations" / "en.json",
    COMPONENT / "translations" / "vi.json",
]


def leaves(node: object, prefix: str = ""):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from leaves(value, f"{prefix}.{key}" if prefix else key)
    else:
        yield prefix, node


class TranslationNullRegressionTest(unittest.TestCase):
    def test_no_null_and_every_leaf_is_a_string(self) -> None:
        for path in TRANSLATION_FILES:
            data = json.loads(path.read_text(encoding="utf-8"))
            for key_path, value in leaves(data):
                self.assertIsNotNone(
                    value, f"{path.name}: {key_path} must not be null"
                )
                self.assertIsInstance(
                    value,
                    str,
                    f"{path.name}: {key_path} leaf must be a string, "
                    f"got {type(value).__name__}",
                )

    def test_media_player_has_no_translation_name_entry(self) -> None:
        for path in TRANSLATION_FILES:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn(
                "media_player",
                data.get("entity", {}),
                f"{path.name}: main entity must not declare a "
                "translation name (null breaks HA setup)",
            )

    def test_media_player_uses_no_translation_key(self) -> None:
        source = (COMPONENT / "media_player.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        super_inits = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "__init__"
            and isinstance(node.func.value, ast.Call)
        ]
        self.assertTrue(super_inits, "media_player must call super().__init__")
        call = super_inits[0]
        # Positional key argument must be None (no translation key)...
        self.assertGreaterEqual(len(call.args), 3)
        self.assertIsInstance(call.args[2], ast.Constant)
        self.assertIsNone(call.args[2].value)
        # ...while the unique_id suffix stays the stable "media_player".
        keywords = {kw.arg: kw.value for kw in call.keywords}
        self.assertIn("unique_suffix", keywords)
        self.assertEqual(keywords["unique_suffix"].value, "media_player")

    def test_base_entity_accepts_key_none(self) -> None:
        source = (COMPONENT / "entity.py").read_text(encoding="utf-8")
        self.assertIn("key: str | None", source)
        self.assertIn("self._attr_translation_key = key", source)


if __name__ == "__main__":
    unittest.main()
