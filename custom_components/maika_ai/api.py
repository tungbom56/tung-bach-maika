"""Async client for the MAIKA cloud (auth, discovery, speaker control).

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
import base64
import codecs
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import uuid4

from .const import (
    APP_DEVICE_TYPE,
    APP_LANGUAGE,
    APP_ORGANIZATION_CODE,
    APP_TIMEZONE,
    APP_VERSION,
    CHATBOT_BASE_URL,
    DEVICE_PAGE_LIMIT,
    MAX_DEVICE_PAGES,
    USERS_BASE_URL,
    WRITABLE_SPEAKER_FIELDS,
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
RETRY_BACKOFF_MAX_SECONDS = 30.0
STREAM_RECONNECT_MAX_SECONDS = 60.0


def retry_delay(attempt: int) -> float:
    """Bounded exponential backoff: 1s, 2s, 4s, ... capped (pure)."""
    return min(
        RETRY_BACKOFF_SECONDS * (2 ** max(0, attempt)),
        RETRY_BACKOFF_MAX_SECONDS,
    )

# Push stream (GET {chatbot}/connect): long-lived response carrying
# framed JSON events. Live playback/volume and mirrored conversation
# text arrive here, not in the REST device record -- the record was
# observed on the real speaker to lag minutes behind SetVolume and to
# never confirm cast playback (2026-12-17/18), so cast verification
# must use this channel (GetDeviceInfo answered over /connect).
FRAME_START = "$START_JSON"
FRAME_END = "$END_JSON"
MAX_STREAM_BUFFER = 1024 * 1024
_WRAPPER_KEYS = ("directive", "event", "message", "response", "data")


def extract_frames(buffer: str) -> tuple[list[dict[str, Any]], str]:
    """Split framed JSON events out of a stream text buffer (pure)."""
    frames: list[dict[str, Any]] = []
    while True:
        start = buffer.find(FRAME_START)
        if start < 0:
            buffer = buffer[-len(FRAME_START):] if len(buffer) > len(FRAME_START) else buffer
            break
        end = buffer.find(FRAME_END, start + len(FRAME_START))
        if end < 0:
            buffer = buffer[start:]
            break
        raw = buffer[start + len(FRAME_START):end].strip()
        buffer = buffer[end + len(FRAME_END):]
        if not raw:
            continue
        try:
            frame = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(frame, dict):
            frames.append(frame)
    if len(buffer) > MAX_STREAM_BUFFER:
        buffer = buffer[-MAX_STREAM_BUFFER:]
    return frames, buffer


def unwrap_directive(frame: dict[str, Any]) -> dict[str, Any]:
    """Find the first nested object carrying a ``header`` dict (pure)."""
    pending: list[dict[str, Any]] = [frame]
    while pending:
        candidate = pending.pop(0)
        if isinstance(candidate.get("header"), dict):
            return candidate
        for key in _WRAPPER_KEYS:
            nested = candidate.get(key)
            if isinstance(nested, dict):
                pending.append(nested)
            elif isinstance(nested, list):
                pending.extend(item for item in nested if isinstance(item, dict))
    return frame


def find_device_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Locate the nested device record inside a stream payload (pure)."""
    pending: list[Any] = [payload]
    while pending:
        candidate = pending.pop(0)
        if not isinstance(candidate, dict):
            continue
        if any(
            key in candidate
            for key in ("device_id", "deviceId", "serial_number", "serialNumber")
        ):
            return candidate
        for key in ("device", "deviceInfo", "device_info", "speaker", "data"):
            nested = candidate.get(key)
            if isinstance(nested, dict):
                pending.append(nested)
            elif isinstance(nested, list):
                pending.extend(nested)
    return payload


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
    """MAIKA cloud client: login, discovery, control commands, settings."""

    def __init__(
        self,
        session: Any,
        login: str,
        password: str,
        client_id: str,
        *,
        session_id: str | None = None,
        base_url: str = USERS_BASE_URL,
        chatbot_base_url: str = CHATBOT_BASE_URL,
        timeout: float = REQUEST_TIMEOUT_SECONDS,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._session = session
        self._login = normalize_login(login)
        self._password = password
        self._client_id = client_id
        self._session_id = session_id or client_id
        self._base_url = base_url.rstrip("/")
        self._chatbot_base_url = chatbot_base_url.rstrip("/")
        self._timeout = timeout
        self._sleep = sleep
        self._token: str | None = None
        self._token_until = 0.0
        self.user_id: int | None = None
        self._auth_lock = asyncio.Lock()
        self._stopping = False
        self.stream_connected = asyncio.Event()
        self.on_frame: Callable[[dict[str, Any]], None] | None = None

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

    def _drop_auth(self, expected_token: str | None = None) -> None:
        """Drop the token, optionally only if it is still the stale one.

        A 401 handler must never erase a newer token another task just
        obtained by re-logging in (concurrent poll + command race).
        """
        if expected_token is not None and self._token != expected_token:
            return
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
        base_url: str | None = None,
        extra_headers: dict[str, str] | None = None,
        raw_body: bytes | None = None,
        allow_non_json: bool = False,
    ) -> tuple[int, Any]:
        """One HTTP round trip with connection-error retries.

        Returns (status, parsed_json). Raises MaikaConnectionError when the
        cloud cannot be reached, MaikaProtocolError on non-JSON bodies
        (unless allow_non_json, used by the command channel).
        """
        attempt = 0
        while True:
            try:
                return await asyncio.wait_for(
                    self._round_trip(
                        method,
                        path,
                        params,
                        body,
                        auth,
                        base_url=base_url,
                        extra_headers=extra_headers,
                        raw_body=raw_body,
                        allow_non_json=allow_non_json,
                    ),
                    timeout=self._timeout,
                )
            except MaikaProtocolError:
                raise
            except Exception as err:  # aiohttp.ClientError, TimeoutError, OSError
                if attempt >= retries:
                    raise MaikaConnectionError(
                        f"Cannot reach MAIKA cloud ({path})"
                    ) from err
                await self._sleep(retry_delay(attempt))
                attempt += 1

    async def _round_trip(
        self,
        method: str,
        path: str,
        params: dict[str, Any] | None,
        body: dict[str, Any] | None,
        auth: bool,
        *,
        base_url: str | None = None,
        extra_headers: dict[str, str] | None = None,
        raw_body: bytes | None = None,
        allow_non_json: bool = False,
    ) -> tuple[int, Any]:
        url = f"{(base_url or self._base_url).rstrip('/')}{path}"
        headers = self._headers(auth=auth)
        if extra_headers:
            headers.update(extra_headers)
        if method == "GET":
            request = self._session.get(url, params=params, headers=headers)
        elif raw_body is not None:
            request = self._session.post(url, data=raw_body, headers=headers)
        elif method == "PUT":
            request = self._session.put(url, json=body, headers=headers)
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
            if status >= 400 or allow_non_json:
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
        used_token = self._token
        status, payload = await self._raw_request(
            method, path, params=params, body=body
        )
        if status == 401:
            _LOGGER.debug("MAIKA token rejected (401); logging in again")
            self._drop_auth(used_token)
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


    # -------------------------------------------------------------- commands
    # Control channel observed in the protocol research: POST
    # {chatbot}/stream with the command envelope base64-encoded in the
    # ``meta`` header and an empty body. The raw access token (no
    # "Bearer") goes in Authorization; it is never logged. Commands are
    # not retried on connection errors (a retried Next would skip two
    # tracks); a 401 triggers exactly one re-login and resend, since a
    # rejected token means the command was not executed.
    def _command_headers(self, meta: dict[str, Any]) -> dict[str, str]:
        encoded = base64.b64encode(
            json.dumps(meta, ensure_ascii=False, separators=(",", ":")).encode()
        ).decode()
        return {
            "Authorization": self._token or "",
            "device-id": self._client_id,
            "device-type": APP_DEVICE_TYPE,
            "version-info": APP_VERSION,
            "olli-session-id": self._session_id,
            "timezone": APP_TIMEZONE,
            "source": APP_DEVICE_TYPE,
            "Content-Type": "application/octet-stream",
            "client-version": APP_VERSION,
            "user-id": str(self.user_id or ""),
            "language-code": APP_LANGUAGE,
            "meta": encoded,
        }

    async def async_send_command(
        self,
        name: str,
        namespace: str,
        payload: dict[str, Any],
        *,
        dialog_request_id: bool = True,
    ) -> None:
        """Send one speaker command; raise a clear error on failure.

        ``dialog_request_id=False`` omits ``dialogRequestId`` from the
        outer header. CommandHandOver is sent that way by both
        reference implementations (outer header is exactly
        messageId/name/namespace; the dialog id lives only in the
        inner AudioPlayer eventHeader), so cast matches it exactly.
        """
        header: dict[str, Any] = {}
        if dialog_request_id:
            header["dialogRequestId"] = str(uuid4())
        header.update(
            {
                "messageId": f"messageId-{uuid4()}",
                "name": name,
                "namespace": namespace,
            }
        )
        meta = {"event": {"header": header, "payload": payload}}
        for attempt in (0, 1):
            await self._ensure_auth()
            used_token = self._token
            status, result = await self._raw_request(
                "POST",
                "/stream",
                auth=False,
                retries=0,
                base_url=self._chatbot_base_url,
                extra_headers=self._command_headers(meta),
                raw_body=b"",
                allow_non_json=True,
            )
            if status == 401 and attempt == 0:
                _LOGGER.debug("MAIKA command token rejected; logging in again")
                self._drop_auth(used_token)
                continue
            break
        if status in (401, 403):
            raise MaikaAuthError(f"MAIKA command auth failed (HTTP {status})")
        if status >= 400:
            raise MaikaConnectionError(
                f"MAIKA command {namespace}/{name} HTTP {status}", status
            )
        if isinstance(result, dict) and result.get("status") is False:
            raise MaikaConnectionError(
                f"MAIKA cloud rejected command {namespace}/{name}"
            )
        _LOGGER.debug("MAIKA command %s/%s accepted (HTTP %s)", namespace, name, status)

    async def async_set_volume(self, serial: str, volume: int) -> None:
        await self.async_send_command(
            "SetVolume",
            "SystemControl",
            {"deviceId": serial, "volume": max(0, min(100, int(volume)))},
        )

    async def async_set_mic_mute(self, serial: str, muted: bool) -> None:
        """Mute/unmute the physical microphone (the ``mute`` field)."""
        await self.async_send_command(
            "Mute" if muted else "Unmute", "Recording", {"deviceId": serial}
        )

    async def async_playback(self, serial: str, command: str) -> None:
        """command: Pause / Resume / Next / Previous (no native Stop)."""
        if command not in {"Pause", "Resume", "Next", "Previous"}:
            raise ValueError(f"Unsupported playback command: {command}")
        await self.async_send_command(
            f"{command}CommandIssued", "PlaybackController", {"deviceId": serial}
        )

    async def async_cast_media(
        self,
        serial: str,
        url: str,
        *,
        title: str | None = None,
        stream_format: str = "AUDIO_MPEG",
        offset_ms: int = 0,
    ) -> None:
        """Hand an audio URL to one speaker (Phase 3 cast).

        Observed protocol: SystemControl/CommandHandOver wrapping an
        AudioPlayer/Play event; the speaker fetches ``url`` itself, so
        it must be reachable from the speaker's network. The URL is
        never logged (it may carry a signed media token).
        """
        card: dict[str, Any] = {"format": stream_format, "url": url, "type": "audio"}
        if title:
            card["title"] = title
        await self.async_send_command(
            "CommandHandOver",
            "SystemControl",
            {
                "fromDeviceId": self._client_id,
                "messageInfo": {
                    "eventHeader": {
                        "dialogRequestId": str(uuid4()),
                        "messageId": f"messageId-{uuid4()}",
                        "name": "Play",
                        "namespace": "AudioPlayer",
                    },
                    "mediaCard": card,
                    "mediaOffset": max(0, int(offset_ms)),
                },
                "toDeviceId": [serial],
            },
            dialog_request_id=False,
        )

    async def async_start_listening(
        self, serial: str, kind: str = "conversation"
    ) -> None:
        """Ask the cloud to mirror speaker events to this client.

        kind="conversation" mirrors recognized speech text;
        kind="media_control" mirrors playback events. Registration is
        per /connect session and must be repeated after reconnect.
        """
        await self.async_send_command(
            "StartListening", "Conversation", {"deviceId": serial, "type": kind}
        )

    async def async_stop_listening(
        self, serial: str, kind: str = "conversation"
    ) -> None:
        await self.async_send_command(
            "StopListening", "Conversation", {"deviceId": serial, "type": kind}
        )

    async def async_reboot(self, serial: str) -> None:
        await self.async_send_command(
            "Reboot", "SystemControl", {"toDeviceId": serial}
        )

    async def async_request_device_info(self, serial: str) -> None:
        await self.async_send_command(
            "GetDeviceInfo",
            "ClientInformation",
            {
                "deviceId": serial,
                "fields": "current_playback,volume,latest_playlist,device_id,mute",
            },
        )

    # ---------------------------------------------------------- push stream
    def _connect_headers(self) -> dict[str, str]:
        """Headers for GET /connect (command headers minus meta/user)."""
        headers = self._command_headers({})
        headers.pop("meta", None)
        headers.pop("client-version", None)
        headers.pop("user-id", None)
        return headers

    def stop(self) -> None:
        """Stop the push-stream loop (entry unload)."""
        self._stopping = True
        self.stream_connected.clear()

    def _handle_frame(self, frame: dict[str, Any]) -> None:
        if frame.get("session_id") or (
            "connected" in frame and isinstance(frame.get("header"), dict)
        ):
            self.stream_connected.set()
        if self.on_frame is not None:
            try:
                self.on_frame(unwrap_directive(frame))
            except Exception:  # noqa: BLE001 - a bad frame must not kill the stream
                _LOGGER.exception("Error handling MAIKA stream frame")

    async def async_listen_forever(self) -> None:
        """Maintain the /connect push stream with backoff reconnect.

        Frames are delivered to ``on_frame`` (already unwrapped). The
        access token is only ever in the Authorization header, never
        logged. A 401 drops auth so the next attempt logs in again.
        """
        try:
            import aiohttp

            timeout: Any = aiohttp.ClientTimeout(
                total=None, connect=30, sock_connect=30, sock_read=180
            )
        except ImportError:  # offline tests inject a fake session
            timeout = None
        delay = 1.0
        while not self._stopping:
            try:
                self.stream_connected.clear()
                await self._ensure_auth()
                request = self._session.get(
                    f"{self._chatbot_base_url}/connect",
                    headers=self._connect_headers(),
                    timeout=timeout,
                )
                used_token = self._token
                async with request as resp:
                    if resp.status == 401:
                        self._drop_auth(used_token)
                        raise MaikaAuthError("MAIKA stream auth expired")
                    if resp.status >= 400:
                        raise MaikaConnectionError(
                            f"MAIKA stream HTTP {resp.status}", resp.status
                        )
                    # Backoff resets only once a real frame arrives: a
                    # cloud that accepts then instantly drops /connect
                    # must not cause a 1-second reconnect loop.
                    buffer = ""
                    decoder = codecs.getincrementaldecoder("utf-8")(
                        errors="replace"
                    )
                    async for chunk in resp.content.iter_any():
                        if self._stopping:
                            return
                        buffer += decoder.decode(chunk)
                        frames, buffer = extract_frames(buffer)
                        for frame in frames:
                            delay = 1.0
                            self._handle_frame(frame)
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 - reconnect loop
                _LOGGER.debug("MAIKA stream disconnected: %s", err)
            self.stream_connected.clear()
            if not self._stopping:
                await self._sleep_interruptible(delay)
                delay = min(delay * 2, STREAM_RECONNECT_MAX_SECONDS)

    async def _sleep_interruptible(self, delay: float) -> None:
        """Backoff sleep that stop() can cut short (entry unload)."""
        remaining = delay
        while remaining > 0 and not self._stopping:
            step = min(0.5, remaining)
            await self._sleep(step)
            remaining -= step

    # -------------------------------------------------------------- settings
    async def async_update_speaker(
        self, internal_id: Any, serial: str, changes: dict[str, Any]
    ) -> None:
        """Write allowlisted speaker settings via REST PUT."""
        bad = set(changes) - WRITABLE_SPEAKER_FIELDS
        if bad:
            raise ValueError(f"Speaker field(s) not writable: {sorted(bad)}")
        if internal_id is None:
            raise MaikaProtocolError("Speaker has no cloud record id to update")
        await self._rest(
            "PUT",
            f"/v1/user-device/{internal_id}",
            body={"id": internal_id, "device_id": serial, **changes},
        )

    async def async_get_tts_voices(self) -> list[dict[str, Any]]:
        """List TTS voices the account can choose from."""
        _status, payload = await self._rest("GET", "/v1/user/tts_speaker_voices")
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            return []
        return [voice for voice in data if isinstance(voice, dict)]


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
