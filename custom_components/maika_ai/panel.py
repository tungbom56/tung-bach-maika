"""Sidebar panel LOA MAIKA (Phase 4, 0.7.0-alpha).

Registers a custom panel automatically during ``async_setup`` so the
user never has to create a dashboard by hand. The frontend is a
dependency-free web component served from this integration; it reads
only real ``maika_ai`` entities from the Home Assistant state machine
and calls real services. No speaker data is simulated: with no
speaker discovered the panel shows an empty state.
"""

from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.components import frontend
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant

from .const import VERSION

_LOGGER = logging.getLogger(__name__)

PANEL_URL_PATH = "loa-maika"
PANEL_TITLE = "LOA MAIKA"
PANEL_ICON = "mdi:speaker"
PANEL_ELEMENT = "maika-ai-panel"
FRONTEND_URL_PREFIX = "/maika_ai_panel"
FRONTEND_DIR = Path(__file__).parent / "frontend"
PANEL_JS_FILE = "maika-ai-panel.js"


def panel_js_url() -> str:
    """Cache-busted URL of the panel script."""
    return f"{FRONTEND_URL_PREFIX}/{PANEL_JS_FILE}?v={VERSION}"


def panel_config() -> dict:
    """Config for the built-in custom panel registration."""
    return {
        "_panel_custom": {
            "name": PANEL_ELEMENT,
            "embed_iframe": False,
            "trust_external": False,
            "js_url": panel_js_url(),
        }
    }


async def async_register_panel(hass: HomeAssistant) -> None:
    """Serve the panel script and register the sidebar entry.

    Idempotent: safe to call on every setup/reload. The panel is
    registered even when no speaker has been discovered yet, so the
    empty state can explain what to check instead of the sidebar
    entry silently missing.
    """
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                FRONTEND_URL_PREFIX,
                str(FRONTEND_DIR),
                cache_headers=True,
            )
        ]
    )
    panels = hass.data.get(frontend.DATA_PANELS) or {}
    if PANEL_URL_PATH in panels:
        frontend.async_remove_panel(hass, PANEL_URL_PATH)
    frontend.async_register_built_in_panel(
        hass,
        component_name="custom",
        sidebar_title=PANEL_TITLE,
        sidebar_icon=PANEL_ICON,
        frontend_url_path=PANEL_URL_PATH,
        config=panel_config(),
        require_admin=False,
    )
    _LOGGER.info("Maika AI panel %s registered at /%s", PANEL_TITLE, PANEL_URL_PATH)
