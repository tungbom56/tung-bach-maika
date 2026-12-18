"""Diagnostics for Maika AI (Phase 2).

Everything returned here is redacted: the login is masked, the password
and token are never included, speaker serials are masked, and Wi-Fi SSIDs
are reported only as present/absent.
"""

from __future__ import annotations

from typing import Any

from .const import CONF_LOGIN, DOMAIN, VERSION
from .models import mask_login

try:  # Home Assistant runtime
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant
except ImportError:  # Offline unit tests
    ConfigEntry = Any  # type: ignore[assignment,misc]
    HomeAssistant = Any  # type: ignore[assignment,misc]


def build_diagnostics(
    entry_data: dict[str, Any],
    entry_options: dict[str, Any],
    coordinator: Any | None,
) -> dict[str, Any]:
    """Build the redacted diagnostics payload (pure, unit-testable)."""
    payload: dict[str, Any] = {
        "integration": {"domain": DOMAIN, "version": VERSION, "phase": 2},
        "entry": {
            "login": mask_login(str(entry_data.get(CONF_LOGIN, ""))),
            "password": "**REDACTED**",
            "client_id_present": bool(entry_data.get("client_id")),
            "options": dict(entry_options),
        },
        "coordinator": None,
    }
    if coordinator is not None:
        payload["coordinator"] = {
            "account": coordinator.client.masked_login,
            "token_present": coordinator.client.has_token,
            "user_id_present": coordinator.client.user_id is not None,
            "stream": coordinator.stream_diagnostics(),
            **coordinator.store.redacted(),
        }
    return payload


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a config entry."""
    coordinator = getattr(entry, "runtime_data", None)
    if coordinator is None:
        coordinator = hass.data.get(DOMAIN, {}).get(entry.entry_id)
    return build_diagnostics(
        dict(entry.data), dict(entry.options), coordinator
    )
