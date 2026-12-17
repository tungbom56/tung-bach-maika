"""Async client for the MAIKA cloud (Phase 1: auth + discovery only).

Protocol observed in the Phase 0 audit of the MIT-licensed reference
repositories (see README attribution). This client talks only to the MAIKA
cloud with the user's own valid account; it never contacts any author's
licence/activation server.

Error taxonomy (never collapsed into a silent empty result):
- MaikaAuthError: credentials rejected, or token still rejected after one
  re-login.
- MaikaConnectionError: cloud unreachable / timeout / HTTP 5xx.
- MaikaProtocolError: response shape unrecognized (envelope changed).
- MaikaEmptyDiscoveryError: login + discovery succeeded but produced zero
  usable speakers; carries the redacted DiscoveryResult diagnosis.

The access token lives only in memory. Passwords/tokens are never logged.
The HTTP session is injected (aiohttp in Home Assistant, a fake in tests),
so this module needs no aiohttp import to be unit-tested offline.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from .const import (
    APP_DEVICE_TYPE,
    APP_LANGUAGE,
    APP_ORGANIZATION_CODE,
    APP_TIMEZONE,
    APP_VERSION,
    DEVICE_PAGE_LIMIT,
    MAX_DEVICE_PAGES,
    USERS_BASE_URL,
)
from .models import (
    DiscoveryResult,
    EnvelopeError,
    extract_rows,
    is_email,
    mask_login,
    normalize_login,
    normalize_speaker,
    parse_rows,
)

_LOGGER = logging.getLogger(__name__)

REQUEST_TIMEOUT_SECONDS = 30.0
MAX_CONNECTION_RETRIES = 2
RETRY_BACKOFF_SECONDS = 1.0


class MaikaError(Exception):
    """Base error for the MAIKA client."""


class MaikaAuthError(MaikaError):
    """Credentials rejected or token unusable after re-login."""


class MaikaConnectionError(MaikaError):
    """MAIKA cloud unreachable, timed out, or returned a server error."""

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class MaikaProtocolError(MaikaError):
    """MAIKA cloud returned a response shape we do not recognize."""


class MaikaEmptyDiscoveryError(MaikaError):
    """Discovery succeeded but yielded zero usable speakers."""

    def __init__(self, result: DiscoveryResult) -> None:
        super().__init__(
            "MAIKA discovery returned no usable speakers: "
            + result.diagnostic_summary()
        )
        self.result = result


class MaikaClient:
    """Minimal MAIKA cloud client: login, speaker list, speaker detail."""

    def __init__(
        self,
        session: Any,
        login: str,
        password: str,
        client_id: str,
        *,
        base_url: str = USERS_BASE_URL,
        timeout: float = REQUEST_TIMEOUT_SECONDS,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._session = session
        self._login = normalize_login(login)
        self._password = password
        self._client_id = client_id
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._sleep = sleep
        self._token: str | None = None
        self._token_until = 0.0
        self.user_id: int | None = None
        self._auth_lock = asyncio.Lock()

    @property
    def masked_login(self) -> str:
        return mask_login(self._login)

    @property
    def has_token(self) -> bool:
        """Diagnostics-safe: whether a token is held, never the token."""
        return self._token is not None

    # ------------------------------------------------------------------ auth
    async def async_login(self) -> None:
        """Log in with phone/email + password; store token in memory only."""
        if is_email(self._login):
            path = "/v1/auth/login"
            body: dict[str, Any] = {
                "device_id": self._client_id,
                "email": self._login,
                "password": self._password,
            }
        else:
            # Endpoint name contains "otp" but, per the Phase 0 audit, it
            # authenticates with the account password; no OTP is involved.
            path = "/v1/auth/otp/login"
            body = {"phone_number": self._login, "password": self._password}
        status, payload = await self._raw_request(
            "POST", path, body=body, auth=False, retries=0
        )
        if status in (400, 401, 403, 404):
            raise MaikaAuthError(f"MAIKA login rejected (HTTP {status})")
        if status >= 400:
            raise MaikaConnectionError(f"MAIKA login HTTP {status}", status)
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict) or not data.get("access_token"):
            raise MaikaAuthError("MAIKA login returned no access token")
        self._token = str(data["access_token"])
        try:
            self.user_id = int(data["id"])
        except (KeyError, TypeError, ValueError) as err:
            self._drop_auth()
            raise MaikaAuthError("MAIKA login returned no user id") from err
        try:
            ttl = int(data.get("expire_time", 86400))
        except (TypeError, ValueError):
            ttl = 86400
        if ttl > 10**9:  # epoch timestamp rather than a duration
            ttl = max(60, ttl - int(time.time()))
        self._token_until = time.monotonic() + max(60, ttl - 60)
        _LOGGER.debug("MAIKA login OK for %s", self.masked_login)

    async def _ensure_auth(self) -> None:
        async with self._auth_lock:
            if self._token is None or time.monotonic() >= self._token_until:
                await self.async_login()

    def _drop_auth(self) -> None:
        self._token = None
        self._token_until = 0.0

    def _headers(self, *, auth: bool = True) -> dict[str, str]:
        headers = {
            "device-type": APP_DEVICE_TYPE,
            "version-info": APP_VERSION,
            "timezone": APP_TIMEZONE,
            "language-code": APP_LANGUAGE,
        }
        if auth and self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    # ------------------------------------------------------------- transport
    async def _raw_request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        auth: bool = True,
        retries: int = MAX_CONNECTION_RETRIES,
    ) -> tuple[int, Any]:
        """One HTTP round trip with connection-error retries.

        Returns (status, parsed_json). Raises MaikaConnectionError when the
        cloud cannot be reached, MaikaProtocolError on non-JSON bodies.
        """
        attempt = 0
        while True:
            try:
                return await asyncio.wait_for(
                    self._round_trip(method, path, params, body, auth),
                    timeout=self._timeout,
                )
            except MaikaProtocolError:
                raise
            except Exception as err:  # aiohttp.ClientError, TimeoutError, OSError
                if attempt >= retries:
                    raise MaikaConnectionError(
                        f"Cannot reach MAIKA cloud ({path})"
                    ) from err
                attempt += 1
                await self._sleep(RETRY_BACKOFF_SECONDS * attempt)

    async def _round_trip(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None,
        body: dict[str, Any] | None,
        auth: bool,
    ) -> tuple[int, Any]:
        url = f"{self._base_url}{path}"
        headers = self._headers(auth=auth)
        if method == "GET":
            request = self._session.get(url, params=params, headers=headers)
        else:
            request = self._session.post(url, json=body, headers=headers)
        async with request as resp:
            raw = await resp.read()
            status = int(resp.status)
        if not raw:
            return status, {}
        try:
            return status, json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as err:
            if status >= 400:
                return status, {}
            raise MaikaProtocolError(f"{path} returned non-JSON") from err

    async def _rest(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
    ) -> tuple[int, Any]:
        """Authenticated request; one re-login + retry on HTTP 401."""
        await self._ensure_auth()
        status, payload = await self._raw_request(
            method, path, params=params, body=body
        )
        if status == 401:
            _LOGGER.debug("MAIKA token rejected (401); logging in again")
            self._drop_auth()
            await self._ensure_auth()
            status, payload = await self._raw_request(
                method, path, params=params, body=body
            )
        if status in (401, 403):
            raise MaikaAuthError(f"MAIKA API auth failed (HTTP {status})")
        if status >= 400:
            raise MaikaConnectionError(f"{path} HTTP {status}", status)
        return status, payload

    # ------------------------------------------------------------- discovery
    # Legitimate query variants, tried in order only while discovery
    # yields zero usable speakers. The account is known-good in the
    # user's case (the MAIKA app shows the speaker for the same phone
    # number), so a zero result must be attributable to the fixed
    # type/organization query, record filtering, the envelope, or the
    # session scope -- each variant isolates one of those. This is a
    # fixed, documented set of at most four list queries, not probing.
    _QUERY_VARIANTS: tuple[tuple[str, dict[str, Any], bool], ...] = (
        (
            "type+organization",
            {"type": "speaker", "organization_code": APP_ORGANIZATION_CODE},
            False,
        ),
        ("type-only", {"type": "speaker"}, False),
        ("organization-only", {"organization_code": APP_ORGANIZATION_CODE}, True),
        ("unfiltered", {}, True),
    )

    async def async_discover_speakers(
        self, *, with_detail: bool = True
    ) -> DiscoveryResult:
        """List all speakers on the account, with full diagnostics.

        Follows pagination while pages come back full. If the primary
        query yields zero usable speakers, the remaining legitimate
        query variants are tried and every attempt is recorded. Zero
        usable speakers is a valid return value here (the caller decides
        whether that is an error); an unrecognized envelope raises
        MaikaProtocolError instead of masquerading as an empty account.
        """
        attempts: list[dict[str, Any]] = []
        best: DiscoveryResult | None = None
        for variant, params, accept_unknown in self._QUERY_VARIANTS:
            result = await self._async_discover_variant(params, accept_unknown)
            attempts.append(
                {
                    "variant": variant,
                    "http_status": result.http_status,
                    "envelope_path": result.envelope_path,
                    "raw": result.raw_count,
                    "accepted": result.accepted_count,
                    "rejected": dict(sorted(result.rejected.items())),
                }
            )
            if best is None or result.raw_count > best.raw_count:
                best = result
            if result.accepted_count > 0:
                best = result
                break
            _LOGGER.debug(
                "MAIKA discovery variant %s: %s",
                variant,
                result.diagnostic_summary(),
            )
        assert best is not None
        best.attempts = attempts
        if with_detail and best.accepted_count:
            await self._async_enrich_details(best)
        _LOGGER.debug("MAIKA discovery: %s", best.diagnostic_summary())
        return best

    async def _async_discover_variant(
        self, base_params: dict[str, Any], accept_unknown_types: bool
    ) -> DiscoveryResult:
        result = DiscoveryResult()
        page = 1
        while page <= MAX_DEVICE_PAGES:
            status, payload = await self._rest(
                "GET",
                "/v1/user-device",
                params={**base_params, "page": page, "limit": DEVICE_PAGE_LIMIT},
            )
            result.http_status = status
            result.pages_fetched += 1
            try:
                rows, envelope = extract_rows(payload)
            except EnvelopeError as err:
                raise MaikaProtocolError(
                    f"Unrecognized device-list envelope: {err}"
                ) from err
            if result.envelope_path is None:
                result.envelope_path = envelope
            before = result.accepted_count
            parse_rows(rows, result, accept_unknown_types=accept_unknown_types)
            if len(rows) < DEVICE_PAGE_LIMIT:
                break
            if page > 1 and result.accepted_count == before:
                # Full page but nothing new: the API is ignoring `page`.
                _LOGGER.debug("MAIKA device list page %s added nothing; stop", page)
                break
            page += 1
        return result

    async def _async_enrich_details(self, result: DiscoveryResult) -> None:
        """Merge per-speaker detail records; failures keep list data."""
        for serial, speaker in list(result.speakers.items()):
            if speaker.internal_id is None:
                continue
            try:
                _status, payload = await self._rest(
                    "GET", f"/v1/user-device/{speaker.internal_id}"
                )
            except MaikaAuthError:
                raise
            except MaikaError:
                result.detail_failures += 1
                continue
            data = payload.get("data") if isinstance(payload, dict) else None
            if not isinstance(data, dict):
                result.detail_failures += 1
                continue
            merged = {**speaker.attributes, **data}
            detailed = normalize_speaker(merged)
            if detailed is None:
                result.detail_failures += 1
                continue
            # Identity must stay the list serial even if detail differs.
            if detailed.device_id != serial:
                merged["device_id"] = serial
                detailed = normalize_speaker(merged) or speaker
            result.speakers[serial] = detailed


async def async_validate_account(client: MaikaClient) -> DiscoveryResult:
    """Login -> token -> discovery, for the config flow.

    Raises MaikaEmptyDiscoveryError (with diagnosis) when the account
    yields zero usable speakers, so no silent 0-speaker entry is created.
    """
    await client.async_login()
    result = await client.async_discover_speakers()
    if result.accepted_count == 0:
        raise MaikaEmptyDiscoveryError(result)
    return result
