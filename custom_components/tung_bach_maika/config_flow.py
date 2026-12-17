"""Config flow for TUNG BACH MAIKA.

Phase 0 alpha: authentication is not implemented yet, so the flow aborts
with an explicit reason instead of collecting credentials it cannot yet
verify. Credentials must never be accepted, stored, or logged before the
real MAIKA authentication protocol is verified in Phase 1.
"""

from __future__ import annotations

from typing import Any

from homeassistant import config_entries

from .const import DOMAIN


class TungBachMaikaConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for TUNG BACH MAIKA."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Abort until Phase 1 authentication is implemented and verified."""
        return self.async_abort(reason="alpha_not_ready")
