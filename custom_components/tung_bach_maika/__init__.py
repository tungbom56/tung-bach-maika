"""TUNG BACH MAIKA integration for Home Assistant.

Phase 2 alpha: core entities and speaker control. Gate 1 passed on the
user's real speaker on 2026-12-17 (one speaker recognized, online).
Setup logs in to the MAIKA cloud, polls discovery via the coordinator
and forwards the entity platforms; speakers discovered later get
entities via the coordinator callback. No speaker state is simulated;
Gate 2 (real-speaker control) is still to be verified.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import MaikaClient
from .const import (
    CONF_CLIENT_ID,
    CONF_LOGIN,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_SESSION_ID,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    PLATFORMS,
)
from .coordinator import TungBachMaikaCoordinator
from .models import mask_login

_LOGGER = logging.getLogger(__name__)

type TungBachMaikaConfigEntry = ConfigEntry[TungBachMaikaCoordinator]


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Set up the integration namespace."""
    hass.data.setdefault(DOMAIN, {})
    return True


async def async_setup_entry(
    hass: HomeAssistant, entry: TungBachMaikaConfigEntry
) -> bool:
    """Set up a config entry: login + first discovery via coordinator."""
    client = MaikaClient(
        async_get_clientsession(hass),
        str(entry.data[CONF_LOGIN]),
        str(entry.data[CONF_PASSWORD]),
        str(entry.data[CONF_CLIENT_ID]),
        session_id=str(entry.data.get(CONF_SESSION_ID) or entry.data[CONF_CLIENT_ID]),
    )
    scan_interval = int(
        entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    )
    coordinator = TungBachMaikaCoordinator(hass, entry, client, scan_interval)
    try:
        await coordinator.async_config_entry_first_refresh()
    except ConfigEntryAuthFailed:
        raise
    except Exception as err:  # UpdateFailed and friends -> retry setup
        raise ConfigEntryNotReady(str(err)) from err
    entry.runtime_data = coordinator
    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _LOGGER.info(
        "TUNG BACH MAIKA Phase 2 alpha loaded for %s: %s speaker(s) "
        "discovered, entities forwarded (%s)",
        mask_login(str(entry.data[CONF_LOGIN])),
        len(coordinator.store.speakers),
        ", ".join(PLATFORMS),
    )
    return True


async def _async_options_updated(
    hass: HomeAssistant, entry: TungBachMaikaConfigEntry
) -> None:
    """Reload the entry when options (scan interval) change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(
    hass: HomeAssistant, entry: TungBachMaikaConfigEntry
) -> bool:
    """Unload a config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        hass.data.get(DOMAIN, {}).pop(entry.entry_id, None)
    return unloaded
