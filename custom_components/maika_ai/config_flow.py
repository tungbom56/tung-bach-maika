"""Config flow for Maika AI (Phase 1).

The flow verifies login -> token -> discovery before creating an entry.
If discovery yields zero usable speakers the entry is NOT created: the
form is shown again with a specific, redacted diagnosis (raw records,
accepted, rejection reasons, query variants tried) so the user can tell
apart a wrong account, a filtered record, a changed envelope, or a
session/scope problem. Credentials are entered only in this HA form,
never via chat, and are never logged.
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import uuid4

try:  # Home Assistant runtime
    import voluptuous as vol
    from homeassistant import config_entries
    from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
    from homeassistant.core import callback
    from homeassistant.helpers.aiohttp_client import async_get_clientsession

    _HAS_HA = True
except ImportError:  # Offline unit tests import the pure helpers only
    _HAS_HA = False

from .api import (
    MaikaAuthError,
    MaikaClient,
    MaikaConnectionError,
    MaikaEmptyDiscoveryError,
    MaikaProtocolError,
    async_validate_account,
)
from .audio import clean_origin
from .const import (
    CONF_CHIME_ENABLED,
    CONF_CLIENT_ID,
    CONF_MEDIA_BASE_URL,
    CONF_TTS_ENTITY_ID,
    CONF_LOGIN,
    CONF_PASSWORD as CONF_MAIKA_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_SESSION_ID,
    CONF_VOICE_AGENT_ID,
    CONF_VOICE_ASSIST_ENABLED,
    CONF_VOICE_FEEDBACK,
    CONF_VOICE_KEYWORD,
    CONF_VOICE_LOCAL_RULES,
    CONF_VOICE_VOLUME,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    MIN_SCAN_INTERVAL,
)
from .models import DiscoveryResult, mask_login, normalize_login
from .voice import FEEDBACK_CHIME, FEEDBACK_MODES

_LOGGER = logging.getLogger(__name__)


def entry_title(login: str, speaker_count: int) -> str:
    """Config-entry title: masked login plus verified speaker count."""
    return f"MAIKA {mask_login(login)} ({speaker_count} loa)"


def discovery_error_placeholders(result: DiscoveryResult) -> dict[str, str]:
    """Redacted diagnosis placeholders for the no-speakers form error."""
    return {"diagnostics": result.diagnostic_summary()}


if _HAS_HA:

    class MaikaAiConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
        """Handle a config flow for Maika AI."""

        VERSION = 1

        def __init__(self) -> None:
            self._reauth_entry: config_entries.ConfigEntry | None = None

        @staticmethod
        @callback
        def async_get_options_flow(
            config_entry: config_entries.ConfigEntry,
        ) -> config_entries.OptionsFlow:
            return MaikaAiOptionsFlow()

        async def _async_validate(
            self, login: str, password: str, client_id: str
        ) -> DiscoveryResult:
            client = MaikaClient(
                async_get_clientsession(self.hass), login, password, client_id
            )
            return await async_validate_account(client)

        async def async_step_user(
            self, user_input: dict[str, Any] | None = None
        ) -> config_entries.ConfigFlowResult:
            """Add a MAIKA account after verifying it really has speakers."""
            errors: dict[str, str] = {}
            placeholders: dict[str, str] = {}
            if user_input is not None:
                login = normalize_login(str(user_input[CONF_USERNAME]))
                password = str(user_input[CONF_PASSWORD])
                await self.async_set_unique_id(login)
                self._abort_if_unique_id_configured()
                client_id = str(uuid4())
                try:
                    result = await self._async_validate(login, password, client_id)
                except MaikaAuthError:
                    errors["base"] = "invalid_auth"
                except MaikaEmptyDiscoveryError as err:
                    errors["base"] = "no_speakers"
                    placeholders = discovery_error_placeholders(err.result)
                    _LOGGER.warning(
                        "MAIKA account %s verified but has no usable "
                        "speakers: %s",
                        mask_login(login),
                        err.result.diagnostic_summary(),
                    )
                except MaikaProtocolError:
                    errors["base"] = "protocol_error"
                except MaikaConnectionError:
                    errors["base"] = "cannot_connect"
                except Exception:  # noqa: BLE001 - surface as unknown, log type only
                    _LOGGER.exception("Unexpected MAIKA config flow error")
                    errors["base"] = "unknown"
                else:
                    return self.async_create_entry(
                        title=entry_title(login, result.accepted_count),
                        data={
                            CONF_LOGIN: login,
                            CONF_MAIKA_PASSWORD: password,
                            CONF_CLIENT_ID: client_id,
                            CONF_SESSION_ID: str(uuid4()),
                        },
                    )
            schema = vol.Schema(
                {
                    vol.Required(CONF_USERNAME): str,
                    vol.Required(CONF_PASSWORD): str,
                }
            )
            return self.async_show_form(
                step_id="user",
                data_schema=schema,
                errors=errors,
                description_placeholders=placeholders or None,
            )

        async def async_step_reauth(
            self, entry_data: dict[str, Any]
        ) -> config_entries.ConfigFlowResult:
            """Start reauthentication for an existing entry."""
            self._reauth_entry = self.hass.config_entries.async_get_entry(
                self.context["entry_id"]
            )
            return await self.async_step_reauth_confirm()

        async def async_step_reauth_confirm(
            self, user_input: dict[str, Any] | None = None
        ) -> config_entries.ConfigFlowResult:
            """Re-verify the account password and update the entry."""
            assert self._reauth_entry is not None
            entry = self._reauth_entry
            login = str(entry.data[CONF_LOGIN])
            errors: dict[str, str] = {}
            placeholders: dict[str, str] = {}
            if user_input is not None:
                password = str(user_input[CONF_PASSWORD])
                client_id = str(entry.data.get(CONF_CLIENT_ID) or uuid4())
                try:
                    await self._async_validate(login, password, client_id)
                except MaikaAuthError:
                    errors["base"] = "invalid_auth"
                except MaikaEmptyDiscoveryError as err:
                    errors["base"] = "no_speakers"
                    placeholders = discovery_error_placeholders(err.result)
                except MaikaProtocolError:
                    errors["base"] = "protocol_error"
                except MaikaConnectionError:
                    errors["base"] = "cannot_connect"
                except Exception:  # noqa: BLE001
                    _LOGGER.exception("Unexpected MAIKA reauth error")
                    errors["base"] = "unknown"
                else:
                    return self.async_update_reload_and_abort(
                        entry,
                        data_updates={CONF_MAIKA_PASSWORD: password},
                        reason="reauth_successful",
                    )
            schema = vol.Schema({vol.Required(CONF_PASSWORD): str})
            return self.async_show_form(
                step_id="reauth_confirm",
                data_schema=schema,
                errors=errors,
                description_placeholders={
                    "login": mask_login(login),
                    **placeholders,
                },
            )

    class MaikaAiOptionsFlow(config_entries.OptionsFlow):
        """Options: poll interval, cast base URL, TTS provider, chime."""

        async def async_step_init(
            self, user_input: dict[str, Any] | None = None
        ) -> config_entries.ConfigFlowResult:
            errors: dict[str, str] = {}
            if user_input is not None:
                base = str(user_input.get(CONF_MEDIA_BASE_URL) or "").strip()
                if base and not clean_origin(base):
                    errors[CONF_MEDIA_BASE_URL] = "invalid_url"
                else:
                    data = dict(user_input)
                    data[CONF_MEDIA_BASE_URL] = clean_origin(base)
                    data[CONF_TTS_ENTITY_ID] = str(
                        data.get(CONF_TTS_ENTITY_ID) or ""
                    ).strip()
                    data[CONF_VOICE_AGENT_ID] = str(
                        data.get(CONF_VOICE_AGENT_ID) or ""
                    ).strip()
                    data[CONF_VOICE_KEYWORD] = str(
                        data.get(CONF_VOICE_KEYWORD) or ""
                    ).strip()
                    return self.async_create_entry(title="", data=data)
            options = self.config_entry.options
            current = int(options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL))
            schema = vol.Schema(
                {
                    vol.Optional(CONF_SCAN_INTERVAL, default=current): vol.All(
                        vol.Coerce(int),
                        vol.Range(min=MIN_SCAN_INTERVAL, max=MAX_SCAN_INTERVAL),
                    ),
                    vol.Optional(
                        CONF_MEDIA_BASE_URL,
                        default=str(options.get(CONF_MEDIA_BASE_URL) or ""),
                    ): str,
                    vol.Optional(
                        CONF_TTS_ENTITY_ID,
                        default=str(options.get(CONF_TTS_ENTITY_ID) or ""),
                    ): str,
                    vol.Optional(
                        CONF_CHIME_ENABLED,
                        default=bool(options.get(CONF_CHIME_ENABLED, True)),
                    ): bool,
                    vol.Optional(
                        CONF_VOICE_ASSIST_ENABLED,
                        default=bool(options.get(CONF_VOICE_ASSIST_ENABLED, False)),
                    ): bool,
                    vol.Optional(
                        CONF_VOICE_AGENT_ID,
                        default=str(options.get(CONF_VOICE_AGENT_ID) or ""),
                    ): str,
                    vol.Optional(
                        CONF_VOICE_KEYWORD,
                        default=str(options.get(CONF_VOICE_KEYWORD) or ""),
                    ): str,
                    vol.Optional(
                        CONF_VOICE_FEEDBACK,
                        default=str(
                            options.get(CONF_VOICE_FEEDBACK) or FEEDBACK_CHIME
                        ),
                    ): vol.In(list(FEEDBACK_MODES)),
                    vol.Optional(
                        CONF_VOICE_VOLUME,
                        default=int(options.get(CONF_VOICE_VOLUME) or 0),
                    ): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
                    vol.Optional(
                        CONF_VOICE_LOCAL_RULES,
                        default=bool(options.get(CONF_VOICE_LOCAL_RULES, True)),
                    ): bool,
                }
            )
            return self.async_show_form(
                step_id="init", data_schema=schema, errors=errors
            )
