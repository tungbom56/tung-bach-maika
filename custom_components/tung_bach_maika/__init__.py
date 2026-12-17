"""TUNG BACH MAIKA integration for Home Assistant.

Phase 0 alpha scaffold. This module intentionally does not create any
device or entity and does not simulate speaker state. Real connectivity
(authentication + device discovery) is Phase 1 and is gated on verifying
at least one real MAIKA speaker on a real account (Gate 1).
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Set up the integration namespace."""
    hass.data.setdefault(DOMAIN, {})
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up a config entry.

    No platforms are forwarded in the alpha scaffold because no device
    connectivity has been verified yet.
    """
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = {}
    _LOGGER.warning(
        "TUNG BACH MAIKA alpha scaffold loaded; device connectivity is not "
        "implemented yet (Phase 1 / Gate 1 pending)"
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return True
