"""Phase 1 offline tests: mock HTTP only, no real cloud, no credentials.

Stdlib-only (the dev environment has no aiohttp/pytest/Home Assistant):
modules are loaded as a package from the component directory and the
HTTP session is a hand-written fake matching the aiohttp call shape the
client uses (session.get/post -> async context manager with .status and
await .read()).
"""

from __future__ import annotations

import asyncio
import importlib
import json
import sys
import types
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
COMPONENT = REPO / "custom_components" / "tung_bach_maika"

# Load the component as a package without Home Assistant installed.
_pkg = types.ModuleType("tung_bach_maika")
_pkg.__path__ = [str(COMPONENT)]
sys.modules.setdefault("tung_bach_maika", _pkg)
api = importlib.import_module("tung_bach_maika.api")
models = importlib.import_module("tung_bach_maika.models")
coordinator = importlib.import_module("tung_bach_maika.coordinator")
diagnostics = importlib.import_module("tung_bach_maika.diagnostics")
config_flow = importlib.import_module("tung_bach_maika.config_flow")

LOGIN_OK = {"data": {"access_token": "fake-token", "id": 42, "expire_time": 86400}}
SPEAKER_ROW = {
    "id": 7,
    "device_id": "MK100B-SERIAL-001",
    "name": "Loa phong ngu",
    "type": "speaker",
    "isOnline": True,
    "firmwareVersion": "2.64",
}


class FakeResponse:
    def __init__(self, status: int, payload: object) -> None:
        self.status = status
        self._raw = (
            payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        )

    async def __aenter__(self) -> "FakeResponse":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def read(self) -> bytes:
        return self._raw


class FakeSession:
    """Queue/handler fake. Handler(method, url, params, body) -> FakeResponse
    or raises to simulate a connection failure."""

    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[dict] = []

    def get(self, url, params=None, headers=None):
        self.calls.append({"method": "GET", "url": url, "params": params})
        return self._handler("GET", url, params, None)

    def post(self, url, json=None, headers=None):
        self.calls.append({"method": "POST", "url": url, "body": json})
        return self._handler("POST", url, None, json)


def make_client(handler) -> tuple[api.MaikaClient, FakeSession]:
    session = FakeSession(handler)
    client = api.MaikaClient(
        session, "0901234567", "fake-password", "client-1",
        sleep=lambda _s: asyncio.sleep(0),
    )
    return client, session


def handler_factory(list_payload, *, detail_payload=None, login_status=200):
    def handler(method, url, params, body):
        if "/v1/auth/" in url:
            return FakeResponse(login_status, LOGIN_OK if login_status == 200 else {})
        if url.rstrip("/").endswith("/v1/user-device"):
            payload = list_payload(params) if callable(list_payload) else list_payload
            return FakeResponse(200, payload)
        if "/v1/user-device/" in url:
            return FakeResponse(200, detail_payload or {"data": {}})
        raise AssertionError(f"unexpected url {url}")

    return handler


class LoginTest(unittest.IsolatedAsyncioTestCase):
    async def test_login_phone_normalized_and_token_held(self) -> None:
        client, session = make_client(handler_factory({"data": [SPEAKER_ROW]}))
        await client.async_login()
        self.assertTrue(client.has_token)
        self.assertEqual(client.user_id, 42)
        body = session.calls[0]["body"]
        self.assertEqual(body["phone_number"], "+84901234567")

    async def test_login_rejected_is_auth_error(self) -> None:
        client, _ = make_client(handler_factory({"data": []}, login_status=401))
        with self.assertRaises(api.MaikaAuthError):
            await client.async_login()

    async def test_login_no_token_is_auth_error(self) -> None:
        def handler(method, url, params, body):
            return FakeResponse(200, {"data": {}})

        client, _ = make_client(handler)
        with self.assertRaises(api.MaikaAuthError):
            await client.async_login()

    async def test_unreachable_cloud_is_connection_error(self) -> None:
        def handler(method, url, params, body):
            raise ConnectionError("boom")

        client, session = make_client(handler)
        # Login does not retry; discovery GET retries then gives up.
        with self.assertRaises(api.MaikaConnectionError):
            await client.async_login()
        self.assertEqual(len(session.calls), 1)


class DiscoveryTest(unittest.IsolatedAsyncioTestCase):
    async def test_discovery_with_speaker_and_detail(self) -> None:
        detail = {"data": {**SPEAKER_ROW, "callingName": "Loa phong ngu", "ssid": "Home"}}
        client, _ = make_client(
            handler_factory({"data": [SPEAKER_ROW]}, detail_payload=detail)
        )
        result = await client.async_discover_speakers()
        self.assertEqual(result.accepted_count, 1)
        speaker = result.speakers["MK100B-SERIAL-001"]
        self.assertTrue(speaker.online)
        self.assertEqual(speaker.firmware_version, "2.64")
        self.assertEqual(speaker.wifi_ssid, "Home")
        self.assertEqual(len(result.attempts), 1)

    async def test_empty_discovery_tries_variants_and_diagnoses(self) -> None:
        client, session = make_client(handler_factory({"data": []}))
        result = await client.async_discover_speakers()
        self.assertEqual(result.accepted_count, 0)
        self.assertEqual(result.raw_count, 0)
        self.assertEqual(
            [a["variant"] for a in result.attempts],
            ["type+organization", "type-only", "organization-only", "unfiltered"],
        )
        self.assertIn("attempts=[", result.diagnostic_summary())

    async def test_filtered_records_counted_with_reasons(self) -> None:
        rows = [
            {"id": 1, "type": "camera", "device_id": "CAM-1"},
            {"id": 2, "type": "speaker"},  # missing serial
            "not-a-record",
            dict(SPEAKER_ROW),
            dict(SPEAKER_ROW),  # duplicate serial
        ]
        client, _ = make_client(handler_factory({"data": rows}))
        result = await client.async_discover_speakers(with_detail=False)
        self.assertEqual(result.raw_count, 5)
        self.assertEqual(result.accepted_count, 1)
        self.assertEqual(result.rejected["unsupported_type:camera"], 1)
        self.assertEqual(result.rejected["missing_serial"], 1)
        self.assertEqual(result.rejected["not_a_record"], 1)
        self.assertEqual(result.rejected["duplicate_serial"], 1)

    async def test_organization_mismatch_falls_back_to_type_only(self) -> None:
        def payload(params):
            if params.get("organization_code"):
                return {"data": []}
            return {"data": [SPEAKER_ROW]}

        client, _ = make_client(handler_factory(payload))
        result = await client.async_discover_speakers(with_detail=False)
        self.assertEqual(result.accepted_count, 1)
        self.assertEqual(
            [a["variant"] for a in result.attempts],
            ["type+organization", "type-only"],
        )

    async def test_unknown_type_code_accepted_in_fallback_variant(self) -> None:
        row = {**SPEAKER_ROW, "type": 3}  # cloud changed the type code

        def payload(params):
            # Server-side type filter excludes it; unfiltered-by-type returns it.
            return {"data": []} if params.get("type") else {"data": [row]}

        client, _ = make_client(handler_factory(payload))
        result = await client.async_discover_speakers(with_detail=False)
        self.assertEqual(result.accepted_count, 1)
        self.assertEqual(result.attempts[-1]["variant"], "organization-only")

    async def test_changed_envelope_is_protocol_error_not_empty(self) -> None:
        client, _ = make_client(handler_factory({"unexpected": {"x": 1}}))
        with self.assertRaises(api.MaikaProtocolError):
            await client.async_discover_speakers()

    async def test_alternate_envelope_accepted(self) -> None:
        client, _ = make_client(
            handler_factory({"data": {"devices": [SPEAKER_ROW]}})
        )
        result = await client.async_discover_speakers(with_detail=False)
        self.assertEqual(result.accepted_count, 1)
        self.assertEqual(result.envelope_path, "$.data.devices")

    async def test_401_then_relogin_then_success(self) -> None:
        state = {"list_calls": 0, "logins": 0}

        def handler(method, url, params, body):
            if "/v1/auth/" in url:
                state["logins"] += 1
                return FakeResponse(200, LOGIN_OK)
            state["list_calls"] += 1
            if state["list_calls"] == 1:
                return FakeResponse(401, {})
            return FakeResponse(200, {"data": [SPEAKER_ROW]})

        client, _ = make_client(handler)
        result = await client.async_discover_speakers(with_detail=False)
        self.assertEqual(result.accepted_count, 1)
        self.assertEqual(state["logins"], 2)  # initial + after 401


class ValidateAccountTest(unittest.IsolatedAsyncioTestCase):
    async def test_zero_speakers_blocked_with_diagnosis(self) -> None:
        client, _ = make_client(handler_factory({"data": []}))
        with self.assertRaises(api.MaikaEmptyDiscoveryError) as ctx:
            await api.async_validate_account(client)
        placeholders = config_flow.discovery_error_placeholders(ctx.exception.result)
        self.assertIn("raw=0", placeholders["diagnostics"])
        self.assertIn("accepted=0", placeholders["diagnostics"])

    async def test_entry_title_masks_login(self) -> None:
        title = config_flow.entry_title("0901234567", 2)
        self.assertNotIn("0901234567", title)
        self.assertIn("2 loa", title)


class CoordinatorStoreTest(unittest.TestCase):
    def _result(self, rows) -> models.DiscoveryResult:
        result = models.DiscoveryResult(http_status=200, envelope_path="$.data")
        models.parse_rows(rows, result)
        return result

    def test_empty_refresh_keeps_known_speakers_stale(self) -> None:
        store = coordinator.SpeakerStore()
        store.apply(self._result([SPEAKER_ROW]))
        kept = store.apply(self._result([]))
        self.assertEqual(len(kept), 1)
        self.assertTrue(store.stale)
        self.assertEqual(store.consecutive_empty, 1)
        self.assertIsNotNone(store.last_empty_result)

    def test_empty_first_discovery_fails_visibly(self) -> None:
        store = coordinator.SpeakerStore()
        with self.assertRaises(coordinator.UpdateFailed):
            store.apply(self._result([]))

    def test_new_speaker_callback_fires(self) -> None:
        store = coordinator.SpeakerStore()
        seen: list[str] = []
        store.add_new_speaker_callback(
            lambda speakers: seen.extend(s.device_id for s in speakers)
        )
        store.apply(self._result([SPEAKER_ROW]))
        other = {**SPEAKER_ROW, "id": 8, "device_id": "MK100B-SERIAL-002"}
        store.apply(self._result([SPEAKER_ROW, other]))
        self.assertEqual(seen, ["MK100B-SERIAL-001", "MK100B-SERIAL-002"])


class DiagnosticsTest(unittest.TestCase):
    def test_diagnostics_redacts_secrets(self) -> None:
        payload = diagnostics.build_diagnostics(
            {"login": "0901234567", "password": "fake-password", "client_id": "x"},
            {"scan_interval": 60},
            None,
        )
        text = json.dumps(payload)
        self.assertNotIn("fake-password", text)
        self.assertNotIn("0901234567", text)
        self.assertEqual(payload["entry"]["password"], "**REDACTED**")


class ModelsTest(unittest.TestCase):
    def test_normalize_login_variants(self) -> None:
        self.assertEqual(models.normalize_login("0901234567"), "+84901234567")
        self.assertEqual(models.normalize_login("+840901234567"), "+84901234567")
        self.assertEqual(models.normalize_login("84 901 234 567"), "+84901234567")
        self.assertEqual(models.normalize_login("User@Example.COM"), "user@example.com")


if __name__ == "__main__":
    unittest.main()
