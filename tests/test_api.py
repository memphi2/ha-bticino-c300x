from __future__ import annotations

import asyncio
import base64
import json
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from aiohttp import ClientError

from custom_components.bticino_c300x import _api_media, maintenance_busy
from custom_components.bticino_c300x._api_normalize import (
    normalize_activations,
    normalize_answering_machine,
    normalize_auth_config_status,
    normalize_device_user_status,
    normalize_doorbell_call,
    normalize_doorbell_video,
    normalize_firewall_status,
    normalize_home_call,
    normalize_legacy_mqtt_status,
    normalize_mqtt_status,
    normalize_qml_patch_status,
    normalize_ringer,
    normalize_self_test,
    normalize_smartphone_forwarding,
    normalize_smartphone_forwarding_mode,
    normalize_ssh_status,
)
from custom_components.bticino_c300x.agent_contracts import (
    AgentDiagnosticsStatus,
    AuthConfigStatus,
    CapabilityPayload,
    DoorbellVideoStatus,
    FirewallStatus,
    HomeCallStatus,
    RingCallStatus,
    SelfTestStatus,
)
from custom_components.bticino_c300x.api import (
    C300XAgentApi,
    C300XAgentApiConnectionError,
    C300XAgentApiError,
    C300XAgentApiResponseError,
    C300XAgentApiUnsupportedError,
    build_agent_base_url,
    display_bridge_callback_fingerprint,
    normalize_agent_diagnostics,
    normalize_answering_machine_messages,
    normalize_memo_id,
    normalize_memos,
    normalize_system_metrics,
    normalize_text_memo_text,
    normalize_video_message_id,
)
from custom_components.bticino_c300x.api_errors import (
    C300XCallNotCurrentError,
    C300XCallUnitPendingError,
    C300XUnitVideoUnsupportedError,
    C300XUnknownUnitError,
)
from custom_components.bticino_c300x.api_validation import (
    normalize_activation_id,
    normalize_stair_light_address,
)
from custom_components.bticino_c300x.const import HEADER_MAINTENANCE_TOKEN

_CONTENT_LENGTH_AUTO = object()


class _FakeContent:
    def __init__(self, raw: bytes, *, chunk: int | None = None) -> None:
        self._raw = raw
        self._chunk = chunk or max(1, len(raw))

    async def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            return self._raw
        return self._raw[:size]

    async def iter_chunked(self, size: int) -> AsyncIterator[bytes]:
        for start in range(0, len(self._raw), self._chunk):
            yield self._raw[start : start + self._chunk]


class _FakeResponse:
    def __init__(
        self,
        status: int = 200,
        text: str = '{"ok": true}',
        body: bytes | None = None,
        content_type: str = "application/json",
        content_length: object = _CONTENT_LENGTH_AUTO,
    ) -> None:
        self.status = status
        self._text = text
        self._body = body
        self.headers = {"Content-Type": content_type}
        self.charset = "utf-8"
        self._content_length_override = content_length

    @property
    def _raw(self) -> bytes:
        return self._body if self._body is not None else self._text.encode()

    @property
    def content_length(self) -> int | None:
        if self._content_length_override is _CONTENT_LENGTH_AUTO:
            return len(self._raw)
        return self._content_length_override

    @property
    def content(self) -> _FakeContent:
        return _FakeContent(self._raw)

    async def __aenter__(self) -> _FakeResponse:
        return self

    async def __aexit__(self, *args: object) -> None:
        return None

    async def text(self) -> str:
        return self._text

    async def read(self) -> bytes:
        return self._raw


class _FakeSession:
    def __init__(
        self,
        response_text: str = '{"ok": true}',
        *,
        response_status: int = 200,
        response_body: bytes | None = None,
        content_type: str = "application/json",
        response_content_length: object = _CONTENT_LENGTH_AUTO,
        response_headers: dict[str, str] | None = None,
    ) -> None:
        self.requests: list[dict[str, object]] = []
        self._response_text = response_text
        self._response_status = response_status
        self._response_body = response_body
        self._content_type = content_type
        self._response_content_length = response_content_length
        self._response_headers = response_headers or {}

    def request(self, *args: object, **kwargs: object) -> _FakeResponse:
        self.requests.append({"args": args, "kwargs": kwargs})
        response = _FakeResponse(
            status=self._response_status,
            text=self._response_text,
            body=self._response_body,
            content_type=self._content_type,
            content_length=self._response_content_length,
        )
        response.headers.update(self._response_headers)
        return response


class _QueuedSession:
    def __init__(self, responses: list[tuple[int, str]]) -> None:
        self.requests: list[dict[str, object]] = []
        self._responses = list(responses)

    def request(self, *args: object, **kwargs: object) -> _FakeResponse:
        self.requests.append({"args": args, "kwargs": kwargs})
        status, text = self._responses.pop(0)
        return _FakeResponse(status=status, text=text)


class _RaisingSession:
    def __init__(self, exception: Exception) -> None:
        self.requests: list[dict[str, object]] = []
        self._exception = exception

    def request(self, *args: object, **kwargs: object) -> _FakeResponse:
        self.requests.append({"args": args, "kwargs": kwargs})
        raise self._exception


@pytest.mark.parametrize("size", [(800, 480), (688, 480), (400, 240), (400, 288)])
def test_snapshot_endpoint_is_authenticated_bounded_and_read_only(size) -> None:
    session = _FakeSession(response_body=b"BM-frame", content_type="image/bmp")
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")
    assert asyncio.run(api.async_doorbell_snapshot(*size)) == (b"BM-frame", "image/bmp")
    # The agent is asked for the exact image size; nothing rescales it later.
    assert session.requests[0]["args"] == (
        "GET",
        f"http://agent.local:8080/api/v1/video/doorbell/snapshot?width={size[0]}&height={size[1]}",
    )
    assert len(session.requests) == 1


@pytest.mark.parametrize("content_length", [None, 1200 * 1024 + 1])
def test_snapshot_endpoint_rejects_oversized_response(content_length) -> None:
    session = _FakeSession(
        response_body=b"x" * (1200 * 1024 + 1),
        content_type="image/bmp",
        response_content_length=content_length,
    )
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")
    with pytest.raises(C300XAgentApiResponseError, match="too large"):
        asyncio.run(api.async_doorbell_snapshot(688, 480))


@pytest.mark.parametrize(("fields", "path"), [
    ({"unit_id": "20_2"}, "/outdoor-units/20_2/video/snapshot"),
    ({"source_id": "tvcc_41_2"}, "/cameras/tvcc_41_2/video/snapshot"),
])
def test_scoped_video_snapshot_uses_exact_authenticated_read_only_path(fields, path):
    from custom_components.bticino_c300x.scoped_media_index import MediaOrigin

    session = _FakeSession(
        response_body=b"idr", content_type="video/h264",
        response_headers={"X-C300X-Video-Generation": "18446744073709551615"},
    )
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")
    assert asyncio.run(api.async_scoped_video_snapshot(MediaOrigin(**fields))) == (b"idr", 2**64 - 1)
    request, = session.requests
    assert request["args"] == ("GET", f"http://agent.local:8080/api/v1{path}")
    assert request["kwargs"]["headers"]["Authorization"] == "Bearer agent-token"
    assert request["kwargs"]["allow_redirects"] is False


@pytest.mark.parametrize(("status", "content_type", "generation", "body"), [
    (200, "video/h264", "", b"idr"),
    (200, "video/h264", "-7", b"idr"),
    (200, "video/h264", "0", b"idr"),
    (200, "video/h264", "18446744073709551616", b"idr"),
    (200, "video/h264", "7", b""),
    (200, "video/h264", "7", b"x" * (256 * 1024 + 1)),
    (200, "image/jpeg", "7", b"idr"),
    (206, "video/h264", "7", b"idr"),
])
def test_scoped_video_snapshot_rejects_untrusted_success(status, content_type, generation, body):
    from custom_components.bticino_c300x.scoped_media_index import MediaOrigin

    session = _FakeSession(
        response_status=status, response_body=body, content_type=content_type,
        response_headers={"X-C300X-Video-Generation": generation}, response_content_length=None,
    )
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")
    with pytest.raises(C300XAgentApiResponseError):
        asyncio.run(api.async_scoped_video_snapshot(MediaOrigin(source_id="tvcc_41")))
    assert len(session.requests) == 1


def test_build_agent_base_url_defaults_to_http() -> None:
    assert build_agent_base_url("agent.local", 8080) == (
        "http://agent.local:8080"
    )


def test_build_agent_base_url_handles_ipv6() -> None:
    assert build_agent_base_url("fd00::1", 8080) == "http://[fd00::1]:8080"


def test_validate_setup_uses_native_agent_version() -> None:
    session = _FakeSession(
        '{"api_version": "1", '
        '"agent": {"implementation": "native-c", "version": "0.2.0"}, '
        '"device": {"id": "c300x-aabbcc001122", '
        '"model": "C100X", "display_kind": "qt5_ondisk", "camera": "fixed", "model_check": "ok", '
        '"board": "BTicino SHARK board (Dig-D/Car-C)", "article": "", "firmware": "1.5.8"}, '
        '"capabilities": {"doorbell_events": true}}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    setup = asyncio.run(api.async_validate_setup())

    assert isinstance(setup, CapabilityPayload)
    assert setup["version"] == "0.2.0"
    assert setup["implementation"] == "native-c"
    assert setup["api_version"] == "1"
    assert setup["device_id"] == "c300x-aabbcc001122"
    assert (setup["model"], setup["display_kind"]) == ("C100X", "qt5_ondisk")
    assert (setup["camera"], setup["model_check"]) == ("fixed", "ok")
    # An empty article number is none.
    assert (setup["board"], setup["article"]) == ("BTicino SHARK board (Dig-D/Car-C)", None)
    assert setup["capabilities"] == {"doorbell_events": True}
    assert session.requests[0]["kwargs"]["timeout"] == 2.0


def test_validate_setup_rejects_non_object_capabilities() -> None:
    session = _FakeSession("[]")
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    with pytest.raises(C300XAgentApiResponseError):
        asyncio.run(api.async_validate_setup())


def test_json_request_rejects_invalid_json() -> None:
    session = _FakeSession("not json")
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    with pytest.raises(C300XAgentApiResponseError, match="invalid JSON"):
        asyncio.run(api.async_home_call_status())


@pytest.mark.parametrize(
    ("exception", "message"),
    [
        (TimeoutError(), "timed out"),
        (ClientError("connection lost"), "connection lost"),
    ],
)
def test_json_request_wraps_transport_errors(
    exception: Exception,
    message: str,
) -> None:
    session = _RaisingSession(exception)
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    with pytest.raises(C300XAgentApiConnectionError, match=message):
        asyncio.run(api.async_home_call_status())


def test_byte_request_reports_unsupported_endpoint() -> None:
    session = _FakeSession(
        '{"error": "missing"}',
        response_status=404,
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    with pytest.raises(C300XAgentApiUnsupportedError, match="missing"):
        asyncio.run(api.async_memo_audio("voice/memo_1"))


@pytest.mark.parametrize(
    "call",
    [
        lambda api: api.async_home_call_status(),
        lambda api: api.async_memo_audio("voice/memo_1"),
        lambda api: api.async_firewall_status(),
    ],
    ids=["json", "bytes", "maintenance"],
)
def test_unknown_agent_route_501_reports_unsupported_endpoint(call: Any) -> None:
    """The agent answers unknown /api/v1 routes with 501 not_implemented."""

    session = _FakeSession(
        '{"ok": false, "error": "not_implemented"}',
        response_status=501,
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    with pytest.raises(C300XAgentApiUnsupportedError, match="not_implemented"):
        asyncio.run(call(api))


def test_smartphone_forwarding_status_does_not_read_the_state_route() -> None:
    session = _QueuedSession([(501, '{"ok": false, "error": "not_implemented"}')])
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    with pytest.raises(C300XAgentApiUnsupportedError):
        asyncio.run(api.async_smartphone_forwarding_status())
    assert [request["args"] for request in session.requests] == [
        ("GET", "http://agent.local:8080/api/v1/smartphone-forwarding"),
    ]


def test_byte_request_reports_http_error() -> None:
    session = _FakeSession(
        '{"message": "media failed"}',
        response_status=503,
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    with pytest.raises(C300XAgentApiConnectionError, match="media failed"):
        asyncio.run(api.async_memo_audio("voice/memo_1"))


@pytest.mark.parametrize(
    ("exception", "message"),
    [
        (TimeoutError(), "timed out"),
        (ClientError("connection reset"), "connection reset"),
    ],
)
def test_byte_request_wraps_transport_errors(
    exception: Exception,
    message: str,
) -> None:
    session = _RaisingSession(exception)
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    with pytest.raises(C300XAgentApiConnectionError, match=message):
        asyncio.run(api.async_memo_audio("voice/memo_1"))


def test_configure_display_bridge_registers_runtime_webhook() -> None:
    session = _FakeSession('{"ok": true, "configured": true, "source": "runtime"}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    result = asyncio.run(
        api.async_configure_display_bridge(
            enabled=True,
            webhook_url="http://ha.local/api/webhook/display",
            shared_secret="shared-secret",
        )
    )

    assert result["source"] == "runtime"
    request = session.requests[0]
    assert request["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/display-bridge",
    )
    assert request["kwargs"]["headers"] == {"Authorization": "Bearer agent-token"}
    assert request["kwargs"]["json"] == {
        "enabled": True,
        "webhook_url": "http://ha.local/api/webhook/display",
        "shared_secret": "shared-secret",
    }


def test_configure_display_bridge_can_disable_runtime_webhook() -> None:
    session = _FakeSession('{"ok": true, "configured": false}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    assert asyncio.run(api.async_configure_display_bridge(enabled=False))["ok"] is True

    assert session.requests[0]["kwargs"]["json"] == {"enabled": False}


def test_display_bridge_status_requests_read_only_endpoint() -> None:
    session = _FakeSession(
        '{"ok": true, "enabled": true, "configured": true, '
        '"callback_hash": "fnv1a64:abc", "source": "runtime"}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    status = asyncio.run(api.async_display_bridge_status())

    assert status["callback_hash"] == "fnv1a64:abc"
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/display-bridge",
    )


@pytest.mark.parametrize("payload", [
    {"topic": "alarm"}, {"topic": "notifications", "unread": True},
    {"topic": "display_bridge.state", "unread": False},
])
def test_notify_display_bridge_event_posts_topic(payload) -> None:
    session = _FakeSession('{"ok": true, "revision": 2, "topic": "alarm"}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    result = asyncio.run(api.async_notify_display_bridge_event(**payload))

    assert result["revision"] == 2
    request = session.requests[0]
    assert request["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/display-bridge/events",
    )
    assert request["kwargs"]["json"] == payload
    assert request["kwargs"]["timeout"] == 2.0


@pytest.mark.parametrize(
    ("method_name", "args", "kwargs", "expected_path", "expected_json"),
    [
        (
            "async_create_text_memo",
            ("hello",),
            {"read": True},
            "/api/v1/memos/text/actions/create",
            {"text_b64": "aGVsbG8=", "read": True},
        ),
        (
            "async_delete_memo",
            ("text/memo_1",),
            {},
            "/api/v1/memos/actions/delete",
            {"id": "text/memo_1"},
        ),
        (
            "async_stop_doorbell_video",
            (),
            {},
            "/api/v1/video/doorbell/actions/stop",
            None,
        ),
        (
            "async_answer_doorbell_call",
            ("0badc0de-3",),
            {},
            "/api/v1/calls/0badc0de-3/actions/answer",
            None,
        ),
        (
            "async_hangup_doorbell_call",
            ("0badc0de-3",),
            {},
            "/api/v1/calls/0badc0de-3/actions/hangup",
            None,
        ),
        (
            "async_unlock_call",
            ("20_2", "0badc0de-3"),
            {},
            "/api/v1/outdoor-units/20_2/actions/unlock-call",
            {"call_id": "0badc0de-3"},
        ),
        (
            "async_unlock_outdoor_unit",
            ("20_2",),
            {"call_id": "0badc0de-3"},
            "/api/v1/outdoor-units/20_2/actions/unlock",
            {"call_id": "0badc0de-3"},
        ),
        (
            "async_start_home_call",
            (),
            {"duration_seconds": 9},
            "/api/v1/calls/home/actions/start",
            {"duration_seconds": 9},
        ),
        (
            "async_stop_home_call",
            (),
            {},
            "/api/v1/calls/home/actions/stop",
            None,
        ),
        (
            "async_migrate_legacy_mqtt_to_native",
            (),
            {},
            "/api/v1/maintenance/mqtt/actions/migrate-legacy",
            {"confirm": "migrate_legacy_mqtt"},
        ),
        (
            "async_restore_homeassistant_media_user_setup",
            (),
            {},
            "/api/v1/maintenance/device-user/actions/restore-homeassistant-setup",
            {"confirm": "restore_ha_user_setup"},
        ),
    ],
)
def test_api_command_methods_use_expected_endpoint_and_payload(
    method_name: str,
    args: tuple[object, ...],
    kwargs: dict[str, object],
    expected_path: str,
    expected_json: dict[str, object] | None,
) -> None:
    calls: list[tuple[str, str, dict[str, object]]] = []
    api = C300XAgentApi(
        _FakeSession(),  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        "maintenance-token",
    )

    async def request_json(method: str, path: str, **request_kwargs: object) -> dict[str, object]:
        calls.append((method, path, request_kwargs))
        return {"ok": True}

    api._request_json = request_json  # type: ignore[method-assign]

    result = asyncio.run(getattr(api, method_name)(*args, **kwargs))

    if "ok" in result:
        assert result["ok"] is True
    assert calls[0][0] == "POST"
    assert calls[0][1] == expected_path
    if expected_json is None:
        assert "json_data" not in calls[0][2]
    else:
        assert calls[0][2]["json_data"] == expected_json


def test_api_control_methods_normalize_payloads_before_posting() -> None:
    calls: list[tuple[str, str, dict[str, object]]] = []
    api = C300XAgentApi(
        _FakeSession(),  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    async def request_json(method: str, path: str, **request_kwargs: object) -> dict[str, object]:
        calls.append((method, path, request_kwargs))
        if path == "/api/v1/smartphone-forwarding":
            return {"mode": "enabled"}
        return {"ok": True}

    api._request_json = request_json  # type: ignore[method-assign]

    forwarding = asyncio.run(api.async_set_smartphone_forwarding_mode(" enabled "))
    stair_light = asyncio.run(api.async_stair_light(" 21 "))
    own_stair_light = asyncio.run(api.async_stair_light())

    assert forwarding["state"] == "enabled"
    assert stair_light == {"ok": True}
    assert own_stair_light == {"ok": True}
    assert calls == [
        (
            "POST",
            "/api/v1/smartphone-forwarding",
            {"json_data": {"mode": "enabled"}},
        ),
        (
            "POST",
            "/api/v1/stair-light/actions/activate",
            {"json_data": {"address": "21"}},
        ),
        # Without an address the agent takes its own.
        (
            "POST",
            "/api/v1/stair-light/actions/activate",
            {"json_data": {}},
        ),
    ]


def test_memo_audio_rejects_text_memo_id_before_request() -> None:
    session = _FakeSession()
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    with pytest.raises(C300XAgentApiResponseError, match="voice memo"):
        asyncio.run(api.async_memo_audio("text/memo_1"))

    assert session.requests == []


def test_api_maintenance_auth_methods_include_safe_payloads_and_headers() -> None:
    calls: list[tuple[str, str, dict[str, object]]] = []
    api = C300XAgentApi(
        _FakeSession(),  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        "maintenance-token",
    )

    async def request_json(method: str, path: str, **request_kwargs: object) -> dict[str, object]:
        calls.append((method, path, request_kwargs))
        return {
            "no_auth": False,
            "api_token_configured": True,
            "maintenance_token_configured": True,
            "maintenance_enabled": True,
            "maintenance_no_auth_allowed": True,
            "mdns_enabled": True,
            "firewall_enabled": True,
            "ipv6_firewall_enabled": True,
        }

    api._request_json = request_json  # type: ignore[method-assign]

    status = asyncio.run(api.async_auth_config_status())

    assert isinstance(status, AuthConfigStatus)
    assert status["maintenance_enabled"] is True
    assert asyncio.run(
        api.async_set_no_auth_enabled(
            True,
            api_token="api",
            maintenance_token="maint",
            maintenance_no_auth_allowed=True,
        )
    )["no_auth"] is False
    assert asyncio.run(api.async_set_mdns_enabled(False))["mdns_enabled"] is True
    assert asyncio.run(
        api.async_configure_device_activations(
            enabled=True,
            auto_discover=False,
            items=[
                {
                    "id": "stair_light",
                    "name": "Stair light",
                    "type": "stair_light",
                    "addressMode": "manual",
                    "address": "22",
                }
            ],
            stair_light_address="22",
        )
    )["maintenance_enabled"] is True
    assert asyncio.run(api.async_set_ipv6_firewall_enabled(True))["ipv6_firewall_enabled"] is True
    assert asyncio.run(api.async_set_firewall_enabled(True))["firewall_enabled"] is True
    assert asyncio.run(api.async_set_maintenance_no_auth_allowed(True))[
        "maintenance_no_auth_allowed"
    ] is True

    assert calls[0] == (
        "GET",
        "/api/v1/maintenance/auth",
        {"extra_headers": {HEADER_MAINTENANCE_TOKEN: "maintenance-token"}},
    )
    posted_payloads = [call[2]["json_data"] for call in calls[1:]]
    assert posted_payloads == [
        {
            "noAuth": True,
            "apiToken": "api",
            "maintenanceToken": "maint",
            "maintenanceNoAuthAllowed": True,
        },
        {"mdnsEnabled": False},
        {
            "activationsEnabled": True,
            "activationsAutoDiscover": False,
            "activationItemsJson": (
                '[{"id":"stair_light","name":"Stair light",'
                '"type":"stair_light","addressMode":"manual","address":"22"}]'
            ),
            "stairLightDefaultAddress": "22",
        },
        {"ipv6FirewallEnabled": True, "maintenanceEnabled": True},
        {"firewallEnabled": True, "maintenanceEnabled": True},
        {"maintenanceNoAuthAllowed": True, "maintenanceEnabled": True},
    ]


@pytest.mark.parametrize(
    ("method_name", "message"),
    [
        ("async_register_event_subscription", "event subscription"),
        ("async_display_bridge_status", "display bridge status"),
        ("async_notify_display_bridge_event", "display bridge event"),
        ("async_diagnostics", "diagnostics"),
    ],
)
def test_api_object_methods_reject_non_object_json(
    method_name: str,
    message: str,
) -> None:
    api = C300XAgentApi(
        _FakeSession(),  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    async def request_json(
        _method: str,
        _path: str,
        **_request_kwargs: object,
    ) -> list[str]:
        return ["not", "an", "object"]

    api._request_json = request_json  # type: ignore[method-assign]
    call_args: tuple[object, ...] = ()
    if method_name == "async_register_event_subscription":
        call_args = ("http://ha.local/api/webhook/events", "token", ["doorbell.pressed"])
    elif method_name == "async_notify_display_bridge_event":
        call_args = ("alarm",)

    with pytest.raises(C300XAgentApiResponseError, match=message):
        asyncio.run(getattr(api, method_name)(*call_args))


def test_api_delete_subscription_uses_expected_headers() -> None:
    calls: list[tuple[str, str, dict[str, object]]] = []
    api = C300XAgentApi(
        _FakeSession(),  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        "maintenance-token",
    )

    async def request_json(method: str, path: str, **request_kwargs: object) -> dict[str, object]:
        calls.append((method, path, request_kwargs))
        return {"ok": True}

    api._request_json = request_json  # type: ignore[method-assign]

    asyncio.run(api.async_delete_event_subscription("sub-1"))

    assert calls == [
        ("DELETE", "/api/v1/events/subscriptions/sub-1", {}),
    ]


def test_byte_request_merges_extra_headers() -> None:
    session = _FakeSession(
        "",
        response_body=b"voice",
        content_type="audio/wav; charset=binary",
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    body, content_type = asyncio.run(
        api._request_bytes("GET", "/api/v1/test.bin", extra_headers={"X-Test": "1"})
    )

    assert body == b"voice"
    assert content_type == "audio/wav"
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
        "X-Test": "1",
    }


def test_api_update_upload_encodes_chunks_and_uses_long_timeout() -> None:
    calls: list[tuple[str, str, dict[str, object]]] = []
    api = C300XAgentApi(
        _FakeSession(),  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        "maintenance-token",
        timeout=5,
    )

    async def request_json(method: str, path: str, **request_kwargs: object) -> dict[str, object]:
        calls.append((method, path, request_kwargs))
        return {"ok": True}

    api._request_json = request_json  # type: ignore[method-assign]

    asyncio.run(
        api.async_prepare_agent_update(bundle_hash="sha256:abc", agent_version="1.2.0")
    )
    asyncio.run(
        api.async_upload_agent_update_chunk(
            path="bin/agent",
            sha256="sha256:file",
            mode="0755",
            offset=3,
            data=b"abc",
            final=True,
        )
    )
    asyncio.run(api.async_apply_agent_update(bundle_hash="sha256:abc"))
    asyncio.run(api.async_normalize_agent_config())
    asyncio.run(api.async_ensure_homeassistant_user(account_label="Home Assistant Test"))

    assert calls[0][1] == "/api/v1/maintenance/update/prepare"
    assert calls[1][2]["json_data"] == {
        "path": "bin/agent",
        "sha256": "sha256:file",
        "mode": "0755",
        "offset": 3,
        "data": "YWJj",
        "final": True,
    }
    assert calls[1][2]["request_timeout"] == 20.0
    assert calls[2][2]["json_data"] == {
        "bundle_hash": "sha256:abc",
        "confirm": "update_agent",
    }
    assert calls[3][2]["json_data"] == {"confirm": "normalize_config"}
    assert calls[4][2]["json_data"] == {
        "confirm": "ensure_homeassistant_user",
        "account_label": "Home Assistant Test",
    }


def test_display_bridge_callback_fingerprint_is_stable() -> None:
    assert display_bridge_callback_fingerprint(
        True,
        "http://ha.local/api/webhook/display",
        "shared-secret",
    ) == "fnv1a64:36c9cd1dc3a06b34"


def test_normalize_doorbell_video_exposes_external_media_owner() -> None:
    status = normalize_doorbell_video(
        {
            "ok": True,
            "available": True,
            "window_available": False,
            "stream_path": "/doorbell-video",
            "bridge": {
                "media_owner": "device_display",
                "external_media_active": True,
                "external_owner": "device_display",
                "last_block_reason": "external_session_active",
            },
        }
    )

    assert status["media_owner"] == "device_display"
    assert status["external_media_active"] is True
    assert status["external_owner"] == "device_display"
    assert status["last_block_reason"] == "external_session_active"
    assert display_bridge_callback_fingerprint(False, "ignored", "ignored") == (
        "fnv1a64:48f6eb502600b569"
    )


def test_agent_http_error_includes_safe_error_name() -> None:
    session = _FakeSession(
        '{"ok": false, "error": "unsupported_webhook_url"}',
        response_status=400,
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    with pytest.raises(
        C300XAgentApiConnectionError,
        match="device agent returned HTTP 400: unsupported_webhook_url",
    ):
        asyncio.run(
            api.async_configure_display_bridge(
                enabled=True,
                webhook_url="https://ha.local/api/webhook/display",
                shared_secret="shared-secret",
            )
        )


@pytest.mark.parametrize(
    "response_text",
    [
        "not json",
        "[]",
        '{"message": "   "}',
    ],
)
def test_agent_http_error_omits_unusable_detail(response_text: str) -> None:
    session = _FakeSession(response_text, response_status=500)
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    with pytest.raises(
        C300XAgentApiConnectionError,
        match="device agent returned HTTP 500$",
    ):
        asyncio.run(api.async_home_call_status())


def test_agent_http_error_compacts_long_detail() -> None:
    session = _FakeSession(
        '{"ok": false, "error": "'
        "very "
        + ("long " * 40)
        + 'error"}',
        response_status=500,
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    with pytest.raises(C300XAgentApiConnectionError) as err:
        asyncio.run(api.async_home_call_status())

    message = str(err.value)
    assert message.startswith("device agent returned HTTP 500: very long")
    assert message.endswith("...")
    assert "\n" not in message


def test_mqtt_status_uses_maintenance_endpoint_and_hides_broker_secret() -> None:
    session = _FakeSession(
        '{"ok": true, "enabled": true, "configured": true, "connected": false, '
        '"subscribed": false, "host_configured": true, '
        '"username_configured": true, "password_configured": true, '
        '"port": 1883, "client_id": "c300x-native-agent", '
        '"command_host": "127.0.0.1", "command_port": 30006, '
        '"topics": {"command": "Bticino/rx", "event": "Bticino/tx", '
        '"json_event": "", "status": "Bticino/start_date", '
        '"availability": "Bticino/LastWillT"}, "qos": 0, '
        '"legacy_installed": true, "legacy_enabled": false, '
        '"legacy_running": false, "exclusive": true}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    status = asyncio.run(api.async_mqtt_status())

    assert status["enabled"] is True
    assert status["host_configured"] is True
    assert status["password_configured"] is True
    assert status["event_topic"] == "Bticino/tx"
    assert status["legacy_installed"] is True
    assert status["legacy_enabled"] is False
    assert status["exclusive"] is True
    assert "host" not in status
    assert "password" not in status
    request = session.requests[0]
    assert request["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/maintenance/mqtt",
    )
    assert request["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
        HEADER_MAINTENANCE_TOKEN: "maintenance-token",
    }


def test_set_mqtt_enabled_posts_only_enabled_flag() -> None:
    session = _FakeSession('{"ok": true, "enabled": false, "configured": true}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    status = asyncio.run(api.async_set_mqtt_enabled(False))

    assert status["enabled"] is False
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/mqtt",
    )
    assert session.requests[0]["kwargs"]["json"] == {"enabled": False}


def test_migrate_legacy_mqtt_posts_explicit_confirmation() -> None:
    session = _FakeSession(
        '{"ok": true, "migrated": true, "legacy_removed": false, '
        '"legacy_disabled": true, '
        '"native_enabled": true}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    result = asyncio.run(api.async_migrate_legacy_mqtt_to_native())

    assert result["native_enabled"] is True
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/mqtt/actions/migrate-legacy",
    )
    assert session.requests[0]["kwargs"]["json"] == {
        "confirm": "migrate_legacy_mqtt"
    }
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
        HEADER_MAINTENANCE_TOKEN: "maintenance-token",
    }


def test_legacy_mqtt_status_uses_separate_maintenance_endpoint() -> None:
    session = _FakeSession(
        '{"ok": true, "enabled": true, "installed": true, "running": false, '
        '"backup_available": true, "native_enabled": false, "exclusive": true, '
        '"script_path": "/etc/tcpdump2mqtt/TcpDump2Mqtt.sh", '
        '"init_link": "/etc/rc5.d/S99TcpDump2Mqtt", '
        '"flexisip_backup_available": true, '
        '"flexisip_restart_marker": true, '
        '"flexisip_reference_state": "legacy_mqtt_patch", '
        '"bridge_blocked": true, "watchdog": true}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    status = asyncio.run(api.async_legacy_mqtt_status())

    assert status["enabled"] is True
    assert status["installed"] is True
    assert status["backup_available"] is True
    assert status["native_enabled"] is False
    assert status["script_path"] == "/etc/tcpdump2mqtt/TcpDump2Mqtt.sh"
    assert status["flexisip_backup_available"] is True
    assert status["flexisip_restart_marker"] is True
    assert status["flexisip_reference_state"] == "legacy_mqtt_patch"
    assert (status["bridge_blocked"], status["watchdog"]) == (True, True)
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/maintenance/legacy-mqtt",
    )


def test_set_legacy_mqtt_enabled_posts_only_enabled_flag() -> None:
    session = _FakeSession('{"ok": true, "enabled": false, "installed": false}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    status = asyncio.run(api.async_set_legacy_mqtt_enabled(False))

    assert status["enabled"] is False
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/legacy-mqtt",
    )
    assert session.requests[0]["kwargs"]["json"] == {"enabled": False}


def test_normalize_legacy_mqtt_status_accepts_minimal_payload() -> None:
    assert normalize_legacy_mqtt_status({"enabled": False}) == {
        "available": True,
        "enabled": False,
        "installed": None,
        "running": None,
        "backup_available": None,
        "native_enabled": None,
        "exclusive": False,
        "script_path": None,
        "init_link": None,
        "flexisip_backup_available": None,
        "flexisip_restart_marker": None,
        "flexisip_reference_state": None,
        "bridge_blocked": None,
        "watchdog": None,
        "raw": {"enabled": False},
    }


def test_normalize_mqtt_status_accepts_minimal_payload() -> None:
    assert normalize_mqtt_status({"enabled": False}) == {
        "available": True,
        "enabled": False,
        "configured": None,
        "connected": None,
        "subscribed": None,
        "host_configured": None,
        "username_configured": None,
        "password_configured": None,
        "port": None,
        "client_id": None,
        "command_host": None,
        "command_port": None,
        "command_topic": None,
        "event_topic": None,
        "json_event_topic": None,
        "status_topic": None,
        "availability_topic": None,
        "qos": None,
        "keepalive_seconds": None,
        "reconnect_initial_seconds": None,
        "reconnect_max_seconds": None,
        "legacy_installed": None,
        "legacy_enabled": None,
        "legacy_running": None,
        "exclusive": False,
        "raw": {"enabled": False},
    }


def test_list_event_subscriptions_requests_authenticated_endpoint() -> None:
    session = _FakeSession(
        '{"ok": true, "subscriptions": ['
        '{"id": "sub-1", "callback_url": "http://ha.local/webhook", '
        '"events": ["agent.restarted"]}]}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    subscriptions = asyncio.run(api.async_list_event_subscriptions())

    assert subscriptions["subscriptions"][0]["id"] == "sub-1"
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/events/subscriptions",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }


def test_auth_config_status_uses_maintenance_endpoint() -> None:
    session = _FakeSession(
        '{"ok": true, "noAuth": true, "api_token_configured": false, '
        '"maintenance_token_configured": true, "restart_required": true, '
        '"maintenance_no_auth_allowed": false, "mdns_enabled": true, '
        '"firewall_enabled": false, "ipv6_firewall_enabled": true, '
        '"activations_enabled": true, "activations_auto_discover": false}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "",
        maintenance_token="maintenance-token",
    )

    status = asyncio.run(api.async_auth_config_status())

    assert status["no_auth"] is True
    assert status["api_token_configured"] is False
    assert status["maintenance_token_configured"] is True
    assert status["restart_required"] is True
    assert status["maintenance_no_auth_allowed"] is False
    assert status["mdns_enabled"] is True
    assert status["firewall_enabled"] is False
    assert status["ipv6_firewall_enabled"] is True
    assert status["activations_enabled"] is True
    assert status["activations_auto_discover"] is False
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/maintenance/auth",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer ",
        HEADER_MAINTENANCE_TOKEN: "maintenance-token",
    }


def test_set_no_auth_sends_maintenance_update_with_tokens() -> None:
    session = _FakeSession('{"ok": true, "noAuth": false}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    status = asyncio.run(
        api.async_set_no_auth_enabled(
            False,
            api_token="configured-agent-token",
            maintenance_token="configured-maintenance-token",
            maintenance_no_auth_allowed=False,
        )
    )

    assert status["no_auth"] is False
    request = session.requests[0]
    assert request["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/auth",
    )
    assert request["kwargs"]["json"] == {
        "noAuth": False,
        "apiToken": "configured-agent-token",
        "maintenanceToken": "configured-maintenance-token",
        "maintenanceNoAuthAllowed": False,
    }


def test_set_mdns_discovery_sends_maintenance_update() -> None:
    session = _FakeSession('{"ok": true, "mdns_enabled": false}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    status = asyncio.run(api.async_set_mdns_enabled(False))

    assert status["mdns_enabled"] is False
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/auth",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
        HEADER_MAINTENANCE_TOKEN: "maintenance-token",
    }
    assert session.requests[0]["kwargs"]["json"] == {"mdnsEnabled": False}


def test_configure_device_activations_sends_maintenance_update() -> None:
    session = _FakeSession(
        '{"ok": true, "activations_enabled": true, '
        '"activations_auto_discover": false}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    status = asyncio.run(
        api.async_configure_device_activations(
            enabled=True,
            auto_discover=False,
            items=[
                {
                    "id": "front_lock",
                    "name": "Front lock",
                    "type": "lock",
                    "addressMode": "manual",
                    "address": "10",
                }
            ],
            stair_light_address="",
        )
    )

    assert status["activations_enabled"] is True
    assert status["activations_auto_discover"] is False
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/auth",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
        HEADER_MAINTENANCE_TOKEN: "maintenance-token",
    }
    assert session.requests[0]["kwargs"]["json"] == {
        "activationsEnabled": True,
        "activationsAutoDiscover": False,
        "activationItemsJson": (
            '[{"id":"front_lock","name":"Front lock","type":"lock",'
            '"addressMode":"manual","address":"10"}]'
        ),
        "stairLightDefaultAddress": "",
    }


def test_set_ipv6_firewall_enabled_sends_maintenance_update() -> None:
    session = _FakeSession('{"ok": true, "ipv6_firewall_enabled": true}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    status = asyncio.run(api.async_set_ipv6_firewall_enabled(True))

    assert status["ipv6_firewall_enabled"] is True
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/auth",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
        HEADER_MAINTENANCE_TOKEN: "maintenance-token",
    }
    assert session.requests[0]["kwargs"]["json"] == {
        "ipv6FirewallEnabled": True,
        "maintenanceEnabled": True,
    }


def test_set_firewall_enabled_sends_maintenance_update() -> None:
    session = _FakeSession('{"ok": true, "firewall_enabled": true}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    status = asyncio.run(api.async_set_firewall_enabled(True))

    assert status["firewall_enabled"] is True
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/auth",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
        HEADER_MAINTENANCE_TOKEN: "maintenance-token",
    }
    assert session.requests[0]["kwargs"]["json"] == {
        "firewallEnabled": True,
        "maintenanceEnabled": True,
    }


def test_set_maintenance_no_auth_sends_maintenance_update() -> None:
    session = _FakeSession('{"ok": true, "maintenance_no_auth_allowed": true}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    status = asyncio.run(api.async_set_maintenance_no_auth_allowed(True))

    assert status["maintenance_no_auth_allowed"] is True
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/auth",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
        HEADER_MAINTENANCE_TOKEN: "maintenance-token",
    }
    assert session.requests[0]["kwargs"]["json"] == {
        "maintenanceEnabled": True,
        "maintenanceNoAuthAllowed": True,
    }


def test_agent_update_methods_use_maintenance_endpoints() -> None:
    session = _FakeSession('{"ok": true}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    asyncio.run(
        api.async_prepare_agent_update(
            bundle_hash="sha256:bundle",
            agent_version="0.3.0",
        )
    )
    asyncio.run(
        api.async_upload_agent_update_chunk(
            path="device_agent/scripts/qml_patch.sh",
            sha256="abc",
            mode="700",
            offset=0,
            data=b"payload",
            final=True,
        )
    )
    asyncio.run(api.async_apply_agent_update(bundle_hash="sha256:bundle"))
    asyncio.run(api.async_normalize_agent_config())

    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/update/prepare",
    )
    assert session.requests[0]["kwargs"]["json"] == {
        "bundle_hash": "sha256:bundle",
        "agent_version": "0.3.0",
    }
    assert session.requests[1]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/update/file",
    )
    assert session.requests[1]["kwargs"]["json"] == {
        "path": "device_agent/scripts/qml_patch.sh",
        "sha256": "abc",
        "mode": "700",
        "offset": 0,
        "data": "cGF5bG9hZA==",
        "final": True,
    }
    assert session.requests[2]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/update/apply",
    )
    assert session.requests[2]["kwargs"]["json"] == {
        "bundle_hash": "sha256:bundle",
        "confirm": "update_agent",
    }
    assert session.requests[3]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/config/actions/normalize",
    )
    assert session.requests[3]["kwargs"]["json"] == {"confirm": "normalize_config"}
    assert session.requests[3]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
        HEADER_MAINTENANCE_TOKEN: "maintenance-token",
    }


def test_maintenance_request_omits_token_when_unconfigured() -> None:
    session = _FakeSession('{"ok": true, "running": false}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    assert asyncio.run(api.async_ssh_status())["running"] is False

    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }


_BUSY = (409, '{"ok": false, "error": "maintenance_busy"}')


def _maintenance_api(session: object) -> C300XAgentApi:
    return C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080", "agent-token", maintenance_token="maintenance-token",
    )


def test_requests_refused_for_a_running_maintenance_job_are_repeated(monkeypatch) -> None:

    async def no_wait(_seconds: float) -> None:
        return None

    monkeypatch.setattr(maintenance_busy.asyncio, "sleep", no_wait)
    calls = {
        "device_user": lambda api: api.async_device_user_status(),
        "ensure_user": lambda api: api.async_ensure_homeassistant_user(account_label="Home"),
        "ssh": lambda api: api.async_set_ssh_enabled(True),
        "video_resolution": lambda api: api.async_video_resolution(live_high=False, ring_high=True),
        "camera_quality": lambda api: api.async_camera_quality(fps=25),
        "qml_status": lambda api: api.async_qml_patch_status(),
    }
    for name, call in calls.items():
        session = _QueuedSession([_BUSY, _BUSY, (200, '{"ok": true, "running": true}')])
        assert isinstance(asyncio.run(call(_maintenance_api(session))), dict), name
        assert len(session.requests) == 3, name
        first, last = session.requests[0], session.requests[-1]
        assert (first["args"], first["kwargs"]["json"]) == (last["args"], last["kwargs"]["json"]), name


def _busy_clock(monkeypatch) -> list[float]:
    """Time passes only in the pauses between two tries."""


    pauses: list[float] = []

    async def pause(seconds: float) -> None:
        pauses.append(seconds)

    monkeypatch.setattr(maintenance_busy.asyncio, "sleep", pause)
    monkeypatch.setattr(maintenance_busy, "monotonic", lambda: sum(pauses))
    return pauses


def test_a_busy_agent_is_given_up_on_after_the_wait(monkeypatch) -> None:
    pauses = _busy_clock(monkeypatch)
    session = _QueuedSession([_BUSY] * 60)
    with pytest.raises(C300XAgentApiConnectionError, match="maintenance_busy"):
        asyncio.run(_maintenance_api(session).async_device_user_status())
    # A read waits as long as a job may take (a QML write with its rollback),
    # with a pause before every new try.
    assert sum(pauses) == 47.0 and len(pauses) == 47 and len(session.requests) == 48

    pauses.clear()
    session = _QueuedSession([_BUSY] * 40)
    with pytest.raises(C300XAgentApiConnectionError, match="maintenance_busy"):
        asyncio.run(_maintenance_api(session).async_set_ssh_enabled(True))
    # An action holds its platform meanwhile and gives up sooner; the last try
    # comes when the three seconds are over.
    assert sum(pauses) == 3.0 and len(session.requests) == 4


def test_a_caller_that_waits_itself_is_not_made_to_wait_twice(monkeypatch) -> None:

    pauses = _busy_clock(monkeypatch)
    session = _QueuedSession([_BUSY] * 60)
    api = _maintenance_api(session)
    with pytest.raises(C300XAgentApiConnectionError, match="maintenance_busy"):
        asyncio.run(maintenance_busy.async_retry_maintenance_busy(
            lambda: api.async_set_ssh_enabled(True)))
    assert sum(pauses) == 47.0 and len(session.requests) == 48


def test_one_predicate_names_the_busy_agent_on_every_route() -> None:
    """A maintenance route and an update route both carry status and code on their error."""

    from custom_components.bticino_c300x.api_errors import (
        C300XAgentUpdateError,
        is_maintenance_busy,
    )

    api = _maintenance_api(_FakeSession())
    for path in ("/api/v1/maintenance/ssh", "/api/v1/maintenance/update/prepare"):
        with pytest.raises(C300XAgentApiConnectionError) as raised:
            api._raise_for_agent_status(*_BUSY, path)
        assert is_maintenance_busy(raised.value), path
        assert (raised.value.http_status, raised.value.agent_state) == (409, "maintenance_busy")
    update = C300XAgentUpdateError("device agent returned HTTP 500: update_apply_failed",
                                   status=500, code="update_apply_failed")
    assert (update.http_status, update.agent_state) == (500, "update_apply_failed")
    assert not is_maintenance_busy(update)
    # Another conflict, or the refusal's text without its status, is no busy agent.
    assert not is_maintenance_busy(C300XAgentApiConnectionError(
        "device agent returned HTTP 409: external_session_active", http_status=409,
        agent_state="external_session_active"))
    assert not is_maintenance_busy(C300XAgentApiConnectionError("device agent returned HTTP 409: maintenance_busy"))


def test_the_busy_wait_lives_outside_the_agent_update():
    """The client imports the wait from a leaf module, not from the update orchestration."""

    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
    imports = {
        node.module for node in ast.walk(ast.parse((root / "_api_core.py").read_text()))
        if isinstance(node, ast.ImportFrom)
    }
    assert "agent_update" not in imports and "maintenance_busy" in imports


def test_other_refusals_are_not_repeated() -> None:
    session = _QueuedSession([(409, '{"ok": false, "error": "external_session_active"}'), (200, "{}")])
    with pytest.raises(C300XAgentApiConnectionError):
        asyncio.run(_maintenance_api(session).async_set_ssh_enabled(True))
    assert len(session.requests) == 1


def test_set_ssh_enabled_uses_switch_endpoint() -> None:
    session = _FakeSession('{"ok": true, "running": true}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    assert asyncio.run(api.async_set_ssh_enabled(True))["running"] is True

    request = session.requests[0]
    assert request["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/ssh",
    )
    assert request["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
        HEADER_MAINTENANCE_TOKEN: "maintenance-token",
    }
    assert request["kwargs"]["json"] == {"enabled": True}


@pytest.mark.parametrize(("configured", "status", "change"), [(5, 20, 80), (100, 100, 100)])
def test_ssh_timeout_allows_the_command_and_followup_status(configured, status, change):
    session = _FakeSession('{"ok": true, "running": true}')
    api = C300XAgentApi(
        session, "http://agent.local:8080", "agent-token",  # type: ignore[arg-type]
        maintenance_token="maintenance-token", timeout=configured,
    )
    asyncio.run(api.async_ssh_status())
    asyncio.run(api.async_set_ssh_enabled(True))
    assert [request["kwargs"]["timeout"] for request in session.requests] == [status, change]


def test_ssh_status_uses_maintenance_endpoint() -> None:
    session = _FakeSession('{"ok": true, "running": true}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    assert asyncio.run(api.async_ssh_status())["running"] is True
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/maintenance/ssh",
    )


def test_reboot_sends_maintenance_token_and_confirmation() -> None:
    session = _FakeSession()
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    assert asyncio.run(api.async_reboot()) == {"ok": True}

    request = session.requests[0]
    assert request["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/reboot",
    )
    assert request["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
        HEADER_MAINTENANCE_TOKEN: "maintenance-token",
    }
    assert request["kwargs"]["json"] == {"confirm": "reboot"}

    # The held patches Repair: the station starts with its patches again.
    asyncio.run(api.async_reboot(retry_patches=True))
    assert session.requests[1]["kwargs"]["json"] == {"confirm": "reboot", "retry_patches": True}


def test_reboot_only_if_idle_asks_the_agent_and_reports_a_busy_station() -> None:
    """The PCMU switch of a new installation restarts only an idle station, as the agent judges it."""

    from custom_components.bticino_c300x.api_errors import C300XStationBusyError

    session = _FakeSession()
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )
    asyncio.run(api.async_reboot(only_if_idle=True))
    assert session.requests[0]["kwargs"]["json"] == {"confirm": "reboot", "only_if_idle": True}

    busy = C300XAgentApi(
        _FakeSession('{"ok": false, "error": "station_busy"}', response_status=409),  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )
    with pytest.raises(C300XStationBusyError):
        asyncio.run(busy.async_reboot(only_if_idle=True))


def test_remove_agent_sends_maintenance_token_and_confirmation() -> None:
    session = _FakeSession('{"ok": true, "action": "remove_agent"}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    assert asyncio.run(api.async_remove_agent())["action"] == "remove_agent"

    request = session.requests[0]
    assert request["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/agent/actions/remove",
    )
    assert request["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
        HEADER_MAINTENANCE_TOKEN: "maintenance-token",
    }
    assert request["kwargs"]["json"] == {"confirm": "remove_agent"}


@pytest.mark.parametrize("only_if_idle", [False, True])
def test_restart_agent_sends_maintenance_token_and_confirmation(only_if_idle) -> None:
    session = _FakeSession('{"ok": true, "action": "restart_agent"}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    assert asyncio.run(api.async_restart_agent(only_if_idle=only_if_idle))["action"] == "restart_agent"

    request = session.requests[0]
    assert request["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/agent/actions/restart",
    )
    assert request["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
        HEADER_MAINTENANCE_TOKEN: "maintenance-token",
    }
    expected = {"confirm": "restart_agent"}
    if only_if_idle:
        expected["only_if_idle"] = True
    assert request["kwargs"]["json"] == expected


@pytest.mark.parametrize("enabled", [False, True])
def test_callback_https_config_uses_authenticated_maintenance_api(enabled) -> None:
    session = _FakeSession(
        '{"ok":true,"https_callbacks_configured":'
        + str(enabled).lower() + ',"restart_required":true}'
    )
    api = C300XAgentApi(
        session, "http://agent.local:8080", "agent-token",
        maintenance_token="maintenance-token",
    )
    status = asyncio.run(api.async_configure_callback_https(enabled))
    assert status.https_callbacks_configured is enabled
    assert status["https_callbacks_configured"] is enabled
    assert status.restart_required
    request = session.requests[0]
    assert request["args"] == (
        "POST", "http://agent.local:8080/api/v1/maintenance/auth",
    )
    assert request["kwargs"]["json"] == {"httpsCallbacksEnabled": enabled}
    assert request["kwargs"]["headers"][HEADER_MAINTENANCE_TOKEN] == "maintenance-token"


def test_qml_patch_status_uses_maintenance_endpoint() -> None:
    session = _FakeSession('{"ok": true, "state": "patched"}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    assert asyncio.run(api.async_qml_patch_status())["state"] == "patched"
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/maintenance/qml-patch",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
        HEADER_MAINTENANCE_TOKEN: "maintenance-token",
    }


def test_reload_gui_sends_maintenance_confirmation() -> None:
    session = _FakeSession('{"ok": true, "action": "reload_gui"}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    assert asyncio.run(api.async_reload_gui())["action"] == "reload_gui"
    request = session.requests[0]
    assert request["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/gui/actions/reload",
    )
    assert request["kwargs"]["json"] == {"confirm": "reload_gui"}


def test_reload_gui_waits_as_long_as_a_display_patch_write() -> None:
    """A Qt 5 display restart first waits for the old display program to end."""

    calls: list[dict[str, object]] = []
    api = C300XAgentApi(
        _FakeSession(),  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        "maintenance-token",
        timeout=5,
    )

    async def request_json(method: str, path: str, **request_kwargs: object) -> dict[str, object]:
        calls.append(request_kwargs)
        return {"ok": True}

    api._request_json = request_json  # type: ignore[method-assign]
    asyncio.run(api.async_reload_gui(display_restart=True))
    asyncio.run(api.async_apply_qml_core_patch())
    assert calls[0]["request_timeout"] == calls[1]["request_timeout"] == 50.0


def test_firewall_status_uses_maintenance_endpoint() -> None:
    session = _FakeSession('{"ok": true, "state": "patched", "patched": true, "api_port": 8091}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    status = asyncio.run(api.async_firewall_status())

    assert isinstance(status, FirewallStatus)
    assert status["patched"] is True
    request = session.requests[0]
    assert request["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/maintenance/firewall",
    )
    assert request["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
        HEADER_MAINTENANCE_TOKEN: "maintenance-token",
    }


def test_apply_firewall_sends_maintenance_confirmation() -> None:
    session = _FakeSession('{"ok": true, "state": "patched", "patched": true, "changed_files": 1}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    assert asyncio.run(api.async_apply_firewall())["changed_files"] == 1
    request = session.requests[0]
    assert request["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/firewall/actions/apply",
    )
    assert request["kwargs"]["json"] == {"confirm": "apply_firewall"}


def test_restore_firewall_sends_maintenance_confirmation() -> None:
    session = _FakeSession('{"ok": true, "state": "original", "patched": false, "changed_files": 1}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    assert asyncio.run(api.async_restore_firewall())["patched"] is False
    request = session.requests[0]
    assert request["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/firewall/actions/restore",
    )
    assert request["kwargs"]["json"] == {"confirm": "restore_firewall"}


def _audio_codec_api(body: str) -> tuple[C300XAgentApi, _FakeSession]:
    session = _FakeSession(body)
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )
    return api, session


def test_audio_codec_status_uses_maintenance_endpoint() -> None:
    api, session = _audio_codec_api(
        '{"ok": true, "supported": true, "state": "speex",'
        ' "configured_state": "speex", "running_state": "speex"}'
    )

    assert asyncio.run(api.async_audio_codec_status())["running_state"] == "speex"
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/maintenance/audio-codec",
    )


def test_apply_audio_codec_sends_confirmation_and_reboot() -> None:
    api, session = _audio_codec_api(
        '{"ok": true, "state": "pcmu", "configured_state": "pcmu",'
        ' "running_state": "speex", "rebooting": true}'
    )

    assert asyncio.run(api.async_apply_audio_codec())["configured_state"] == "pcmu"
    request = session.requests[0]
    assert request["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/audio-codec/actions/apply",
    )
    assert request["kwargs"]["json"] == {
        "confirm": "apply_audio_codec_patch",
        "reboot": True,
    }


def test_restore_audio_codec_can_defer_reboot() -> None:
    api, session = _audio_codec_api(
        '{"ok": true, "state": "speex", "configured_state": "speex",'
        ' "running_state": "pcmu", "rebooting": false}'
    )

    assert asyncio.run(api.async_restore_audio_codec(reboot=False))["configured_state"] == "speex"
    request = session.requests[0]
    assert request["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/audio-codec/actions/restore",
    )
    assert request["kwargs"]["json"] == {
        "confirm": "restore_audio_codec_patch",
        "reboot": False,
    }


def test_camera_quality_reads_without_a_body_and_saves_only_the_given_values() -> None:
    api, session = _audio_codec_api('{"ok": true, "supported": true, "bitrate_kbps": 800, "fps": 25}')

    assert asyncio.run(api.async_camera_quality())["fps"] == 25
    asyncio.run(api.async_camera_quality(fps=25))
    asyncio.run(api.async_camera_quality(bitrate_kbps=3000, fps=20))
    asyncio.run(api.async_camera_quality(size="720x576"))
    url = "http://agent.local:8080/api/v1/maintenance/camera-quality"
    assert [request["args"] for request in session.requests] == [
        ("GET", url), ("POST", url), ("POST", url), ("POST", url)]
    assert session.requests[3]["kwargs"]["json"] == {
        "confirm": "apply_camera_quality", "size": "720x576", "reboot": True}
    assert session.requests[0]["kwargs"].get("json") is None
    assert session.requests[1]["kwargs"]["json"] == {
        "confirm": "apply_camera_quality", "fps": 25, "reboot": True}
    assert session.requests[2]["kwargs"]["json"] == {
        "confirm": "apply_camera_quality", "bitrate_kbps": 3000, "fps": 20, "reboot": True}
    for request in session.requests:
        assert request["kwargs"]["headers"]["X-Bticino-C300X-Maintenance-Token"] == "maintenance-token"


def test_announcement_goes_in_small_pieces_in_order_and_is_then_played() -> None:
    api, session = _audio_codec_api('{"ok": true, "playing": true, "result": ""}')
    sound = bytes(range(256)) * 40

    asyncio.run(api.async_play_announcement(sound, 60))
    assert asyncio.run(api.async_announcement_status())["playing"] is True
    asyncio.run(api.async_stop_announcement())

    root = "http://agent.local:8080/api/v1/announcements"
    assert [request["args"] for request in session.requests] == [
        ("POST", root + "/audio"), ("POST", root + "/audio"), ("POST", root + "/audio"),
        ("POST", root + "/actions/play"), ("GET", root), ("POST", root + "/actions/stop")]
    pieces = [request["kwargs"]["json"] for request in session.requests[:3]]
    assert [piece["offset"] for piece in pieces] == [0, 4500, 9000]
    assert b"".join(base64.b64decode(piece["data"]) for piece in pieces) == sound
    # The agent reads request line, headers and body into 8192 bytes; the
    # headers of this client take well under 1024 of them.
    assert max(len(json.dumps(piece)) for piece in pieces) + 1024 < 8192
    assert session.requests[3]["kwargs"]["json"] == {"volume": 60}


def test_ipv6_firewall_methods_use_separate_maintenance_endpoint() -> None:
    session = _FakeSession('{"ok": true, "state": "patched", "patched": true, "family": "ipv6"}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    status = asyncio.run(api.async_ipv6_firewall_status())

    assert isinstance(status, FirewallStatus)
    assert status["family"] == "ipv6"
    assert asyncio.run(api.async_apply_ipv6_firewall())["patched"] is True
    assert asyncio.run(api.async_restore_ipv6_firewall())["patched"] is True
    assert [request["args"] for request in session.requests] == [
        ("GET", "http://agent.local:8080/api/v1/maintenance/ipv6-firewall"),
        (
            "POST",
            "http://agent.local:8080/api/v1/maintenance/ipv6-firewall/actions/apply",
        ),
        (
            "POST",
            "http://agent.local:8080/api/v1/maintenance/ipv6-firewall/actions/restore",
        ),
    ]
    assert session.requests[1]["kwargs"]["json"] == {
        "confirm": "apply_ipv6_firewall"
    }
    assert session.requests[2]["kwargs"]["json"] == {
        "confirm": "restore_ipv6_firewall"
    }


def test_apply_qml_patch_sends_maintenance_confirmation() -> None:
    session = _FakeSession('{"ok": true, "state": "patched"}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    assert asyncio.run(api.async_apply_qml_patch())["state"] == "patched"
    request = session.requests[0]
    assert request["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/qml-patch/actions/apply",
    )
    # Without a layout the agent keeps the one on the device.
    assert request["kwargs"]["json"] == {"confirm": "apply_qml_patch"}


@pytest.mark.parametrize("dynamic_homepage", [True, False])
def test_apply_qml_patch_sends_dynamic_homepage_flag(dynamic_homepage: bool) -> None:
    session = _FakeSession('{"ok": true, "state": "patched"}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    assert (
        asyncio.run(api.async_apply_qml_patch(dynamic_homepage=dynamic_homepage))["state"]
        == "patched"
    )
    request = session.requests[0]
    assert request["kwargs"]["json"] == {
        "confirm": "apply_qml_patch",
        "dynamic_homepage": dynamic_homepage,
    }


@pytest.mark.parametrize("mode", ["qml", "app", "renderer"])
def test_qml_patch_display_mode_round_trip(mode: str) -> None:
    session = _FakeSession(f'{{"ok":true,"patched":true,"display_mode":"{mode}"}}')
    api = C300XAgentApi(session, "http://agent.local:8080", "token", maintenance_token="maintenance")
    result = asyncio.run(api.async_apply_qml_patch(dynamic_homepage=False, display_mode=mode))
    assert session.requests[0]["kwargs"]["json"] == {
        "confirm": "apply_qml_patch", "dynamic_homepage": False, "display_mode": mode,
    }
    assert result["display_mode"] == mode


def test_apply_qml_core_patch_sends_maintenance_confirmation() -> None:
    session = _FakeSession(
        '{"ok": true, "state": "original", "core_state": "patched", "core_patched": true}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    assert asyncio.run(api.async_apply_qml_core_patch())["core_patched"] is True
    request = session.requests[0]
    assert request["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/qml-patch/actions/apply-core",
    )
    assert request["kwargs"]["json"] == {"confirm": "apply_qml_core_patch"}


def test_restore_qml_patch_sends_maintenance_confirmation() -> None:
    session = _FakeSession('{"ok": true, "state": "original"}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    assert asyncio.run(api.async_restore_qml_patch())["state"] == "original"
    request = session.requests[0]
    assert request["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/qml-patch/actions/restore",
    )
    assert request["kwargs"]["json"] == {"confirm": "restore_qml_patch"}


def test_system_metrics_requests_authenticated_metrics_endpoint() -> None:
    session = _FakeSession(
        '{"ok": true, "cpu_count": 2, "cpu_usage_percent": 3.5, '
        '"load_1m": 0.12, "load_5m": 0.34, '
        '"load_15m": 0.56, "load_1m_percent": 6.0, '
        '"load_5m_percent": 17.0, "load_15m_percent": 28.0, '
        '"memory_total_kb": 262144, "memory_available_kb": 196608, '
        '"memory_used_kb": 65536, "memory_usage_percent": 25.0, '
        '"temperature_c": 41.2, "instance_id": "0123456789abcdef0123456789abcdef", '
        '"sample_sequence": 4, "sample_age_ms": 120, "sample_interval_ms": 30000, '
        '"sample_interval_seconds": 30, "heartbeat_seconds": 600}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    assert asyncio.run(api.async_system_metrics())["load_1m"] == 0.12
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/system/metrics",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }


def test_agent_diagnostics_requests_authenticated_endpoint() -> None:
    session = _FakeSession(
        '{"ok": true, "agent_write_count": 2, "last_write_class": "config", '
        '"last_write_reason": "updated", '
        '"last_wake_reason": "api", "open_fd_count": 7}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    status = asyncio.run(api.async_diagnostics())

    assert isinstance(status, AgentDiagnosticsStatus)
    assert status["agent_write_count"] == 2
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/diagnostics",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }


def test_device_user_status_requests_read_only_endpoint() -> None:
    session = _FakeSession(
        '{"ok": true, "supported": true, "homeassistant_user_present": true, '
        '"media_identity_available": true, '
        '"routes_consistent": false}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    status = asyncio.run(api.async_device_user_status())

    assert status["supported"] is True
    assert status["homeassistant_user_present"] is True
    assert status["media_identity_available"] is True
    assert status["routes_consistent"] is False
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/device-user",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }


def test_self_test_requests_read_only_endpoint() -> None:
    session = _FakeSession(
        '{"api_version":"1.1","agent_version":"1.2.0","firmware_family":"1.7.x",'
        '"ok":false,"checks":{"startup":{"ok":false,"reason":"startup_link_missing"}}}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    status = asyncio.run(api.async_self_test())

    assert isinstance(status, SelfTestStatus)
    assert status.ok is False
    assert status.checks["startup"].reason == "startup_link_missing"
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/self-test",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }
    assert session.requests[0]["kwargs"]["timeout"] == 2.0


def test_normalize_self_test_rejects_non_object() -> None:
    with pytest.raises(C300XAgentApiResponseError):
        normalize_self_test([])


def test_ensure_homeassistant_user_sends_maintenance_confirmation() -> None:
    session = _FakeSession(
        '{"ok": true, "supported": true, "homeassistant_user_present": true, '
        '"media_identity_available": true, "routes_consistent": true}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    status = asyncio.run(api.async_ensure_homeassistant_user())

    assert status["homeassistant_user_present"] is True
    assert status["routes_consistent"] is True
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/maintenance/device-user/actions/ensure-homeassistant",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
        HEADER_MAINTENANCE_TOKEN: "maintenance-token",
    }
    assert session.requests[0]["kwargs"]["json"] == {
        "confirm": "ensure_homeassistant_user"
    }
    assert session.requests[0]["kwargs"]["timeout"] == 50.0


@pytest.mark.parametrize("method", [
    "async_ensure_homeassistant_user", "async_restore_homeassistant_media_user_setup",
])
def test_media_user_label_writes_wait_like_a_display_write(method: str) -> None:
    """The agent writes the label with qml_patch.sh, GUI restart included, before it answers."""

    session = _FakeSession('{"ok": true, "supported": true}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )
    asyncio.run(getattr(api, method)())
    assert session.requests[0]["kwargs"]["timeout"] == 50.0


def test_ensure_homeassistant_user_can_send_account_label() -> None:
    session = _FakeSession(
        '{"ok": true, "supported": true, "homeassistant_user_present": true, '
        '"account_label": "Home Assistant Test", '
        '"media_identity_available": true, "routes_consistent": true}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
    )

    status = asyncio.run(
        api.async_ensure_homeassistant_user(account_label="Home Assistant Test")
    )

    assert status["account_label"] == "Home Assistant Test"
    assert session.requests[0]["kwargs"]["json"] == {
        "confirm": "ensure_homeassistant_user",
        "account_label": "Home Assistant Test",
    }


def test_activate_doorbell_video_requests_authenticated_endpoint() -> None:
    session = _FakeSession('{"ok": true, "audio": true}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    assert asyncio.run(api.async_activate_doorbell_video(audio=True)) == {
        "ok": True,
        "audio": True,
    }
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/video/doorbell/actions/activate",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }
    assert session.requests[0]["kwargs"]["json"] == {"audio": True}


def test_set_doorstation_audio_level_requests_runtime_endpoint() -> None:
    session = _FakeSession('{"ok": true}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    assert asyncio.run(api.async_set_doorstation_audio_level(9, -2, "mild", None)) == {"ok": True}
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/video/doorbell/audio",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }
    assert session.requests[0]["kwargs"]["json"] == {
        "door_level_db": 9, "fine_gain_db": -2, "hum_filter": "mild", "hum_notch": None,
    }


def test_set_doorstation_audio_level_sends_the_learned_notches() -> None:
    session = _FakeSession('{"ok": true}')
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]

    asyncio.run(api.async_set_doorstation_audio_level(0, 0, "strong", {"step_mhz": 50000, "top_hz": 1450}))

    assert session.requests[0]["kwargs"]["json"] == {
        "door_level_db": 0, "fine_gain_db": 0, "hum_filter": "strong",
        "hum_notch": {"step_mhz": 50000, "top_hz": 1450},
    }


def test_activate_doorbell_video_accepts_active_ring_conflict() -> None:
    session = _QueuedSession(
        [
            (
                409,
                '{"ok": false, "error": "external_session_active"}',
            ),
            (
                200,
                '{"available": true, "window_available": false, '
                '"stream_path": "/doorbell-video", "audio_stream_path": "/doorbell", '
                '"bridge": {"media_owner": "ring", "ring_call_active": true, '
                '"ring_media_active": false}}',
            ),
        ]
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    response = asyncio.run(api.async_activate_doorbell_video(audio=True))

    assert response["ok"] is True
    assert response["ring_active"] is True
    assert response["status"]["window_available"] is False
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/video/doorbell/actions/activate",
    )
    assert session.requests[1]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/video/doorbell/status",
    )


def test_activate_doorbell_video_reraises_unrelated_conflict() -> None:
    session = _FakeSession(
        '{"ok": false, "error": "busy"}',
        response_status=409,
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    with pytest.raises(C300XAgentApiConnectionError, match="busy"):
        asyncio.run(api.async_activate_doorbell_video(audio=False))


def test_activate_doorbell_video_reraises_external_conflict_without_ring() -> None:
    session = _QueuedSession(
        [
            (
                409,
                '{"ok": false, "error": "external_session_active"}',
            ),
            (
                200,
                '{"available": true, "window_available": false, '
                '"stream_path": "/doorbell-video", '
                '"bridge": {"media_owner": "device_display"}}',
            ),
        ]
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    with pytest.raises(C300XAgentApiConnectionError, match="external_session_active"):
        asyncio.run(api.async_activate_doorbell_video(audio=True))


def test_doorbell_video_status_uses_reference_status_endpoint() -> None:
    session = _FakeSession(
        '{"available": true, "stream_path": "/doorbell-video", '
        '"audio_stream_path": "/doorbell"}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    status = asyncio.run(api.async_doorbell_video_status())

    assert isinstance(status, DoorbellVideoStatus)
    assert status["stream_path"] == "/doorbell-video"
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/video/doorbell/status",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }


def test_doorbell_video_status_does_not_fallback_to_legacy_state() -> None:
    session = _QueuedSession(
        [
            (404, '{"error": "not_found"}'),
            (
                200,
                '{"state": {"video_available": true, "video_stream_path": "/legacy"}}',
            ),
        ]
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    with pytest.raises(C300XAgentApiUnsupportedError):
        asyncio.run(api.async_doorbell_video_status())

    assert [request["args"] for request in session.requests] == [
        ("GET", "http://agent.local:8080/api/v1/video/doorbell/status"),
    ]


def test_stop_doorbell_video_requests_authenticated_endpoint() -> None:
    session = _FakeSession('{"ok": true}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    assert asyncio.run(api.async_stop_doorbell_video()) == {"ok": True}
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/video/doorbell/actions/stop",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }


@pytest.mark.parametrize("ready", [True, False, None, 0, 1, "true"])
def test_doorbell_call_status_preserves_strict_transport_readiness(ready) -> None:
    session = _FakeSession(json.dumps({
        "answered": True, "audio_active": True, "talkback_ready": ready,
    }))
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")
    status = asyncio.run(api.async_doorbell_call_status())
    assert status.talkback_ready is (ready is True)
    assert status["talkback_ready"] is (ready is True)


def test_doorbell_call_status_requests_authenticated_endpoint() -> None:
    session = _FakeSession(
        '{"ok": true, "supported": true, "active": true, '
        '"early_media_active": true, "audio_active": false, '
        '"answer_requested": false, "answered": false, "can_answer": true, '
        '"hangup_requested": true, "can_hangup": true, "talkback_ready": false, '
        '"media_owner": "ring", "ring_receiver_running": true, "ring_registered": true, '
        '"capture_supported": false, "open_fds": 5, "active_threads": 2}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    status = asyncio.run(api.async_doorbell_call_status())

    assert isinstance(status, RingCallStatus)
    assert status["active"] is True
    assert status["can_answer"] is True
    assert status["hangup_requested"] is True
    assert status["capture_supported"] is False
    assert status["talkback_ready"] is False
    assert status["open_fds"] == 5
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/calls/doorbell/status",
    )


_CALLS = (
    '{"ok": true, "boot_id": "0badc0de", "current_call_id": "0badc0de-2", "calls": ['
    '{"call_id": "0badc0de-2", "kind": "ring", "state": "ringing", "unit": "21",'
    ' "attribution": "caller_frame", "answered_by": null, "end_reason": null, "can_hangup": true},'
    '{"call_id": "0badc0de-1", "kind": "ring", "state": "answered", "unit": null,'
    ' "attribution": "pending", "answered_by": "ha", "end_reason": null, "can_hangup": true}]}'
)


def test_answer_without_a_call_id_answers_the_agents_current_call() -> None:
    session = _QueuedSession([(200, _CALLS), (200, '{"ok": true, "answer_requested": true}')])
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]

    assert asyncio.run(api.async_answer_doorbell_call()) == {"ok": True, "answer_requested": True}
    assert [request["args"] for request in session.requests] == [
        ("GET", "http://agent.local:8080/api/v1/calls"),
        ("POST", "http://agent.local:8080/api/v1/calls/0badc0de-2/actions/answer"),
    ]


_VIEW = (
    '{"ok": true, "boot_id": "0badc0de", "current_call_id": "0badc0de-5", "calls": ['
    '{"call_id": "0badc0de-5", "kind": "view", "state": "viewing", "unit": "20",'
    ' "attribution": "caller_frame", "answered_by": null, "end_reason": null, "can_hangup": true}]}'
)


def test_a_live_view_is_hung_up_but_never_answered() -> None:
    # Without a ring the agent's current call is the on-demand view.
    session = _QueuedSession([(200, _VIEW)])
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    with pytest.raises(C300XCallNotCurrentError) as raised:
        asyncio.run(api.async_answer_doorbell_call())
    assert raised.value.current_call_id == "0badc0de-5"
    assert len(session.requests) == 1

    session = _QueuedSession([(200, _VIEW), (200, '{"ok": true}')])
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    assert asyncio.run(api.async_hangup_doorbell_call()) == {"ok": True}
    assert session.requests[-1]["args"] == (
        "POST", "http://agent.local:8080/api/v1/calls/0badc0de-5/actions/hangup",
    )


def test_hangup_without_a_current_call_sends_nothing() -> None:
    session = _QueuedSession([(200, '{"ok": true, "boot_id": "0badc0de", "current_call_id": null, "calls": []}')])
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]

    with pytest.raises(C300XCallNotCurrentError) as raised:
        asyncio.run(api.async_hangup_doorbell_call())
    assert raised.value.current_call_id is None
    assert len(session.requests) == 1


def test_a_stale_call_id_raises_call_not_current_with_the_current_call() -> None:
    session = _FakeSession(
        '{"ok": false, "error": "call_not_current", "current_call_id": "0badc0de-4"}',
        response_status=409,
    )
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]

    with pytest.raises(C300XCallNotCurrentError) as raised:
        asyncio.run(api.async_hangup_doorbell_call("0badc0de-3"))
    assert raised.value.current_call_id == "0badc0de-4"
    assert raised.value.http_status == 409


_UNIT_PENDING = (409, '{"ok": false, "error": "call_unit_pending", "call_id": "0badc0de-6", "retry_after_ms": 700}')


@pytest.mark.parametrize("status", [404, 501])
def test_unsupported_strict_unlock_never_retries_ordinary_unlock(status: int) -> None:
    session = _QueuedSession([(status, '{"ok":false,"error":"not_implemented"}')])
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    with pytest.raises(C300XAgentApiUnsupportedError):
        asyncio.run(api.async_unlock_call("22_1", "0badc0de-3"))
    assert [r["args"] for r in session.requests] == [
        ("POST", "http://agent.local:8080/api/v1/outdoor-units/22_1/actions/unlock-call"),
    ]


@pytest.mark.parametrize(
    ("method", "path", "success"),
    [
        ("async_unlock_outdoor_unit", "/api/v1/outdoor-units/current/actions/unlock", '{"ok": true, "unit": "21"}'),
        ("async_activate_doorbell_video", "/api/v1/video/doorbell/actions/activate", '{"ok": true, "audio": true}'),
    ],
)
def test_the_current_unit_is_asked_again_until_the_ring_names_it(
    monkeypatch: pytest.MonkeyPatch, method: str, path: str, success: str,
) -> None:
    # Right after a ring the agent does not know the calling unit yet; the
    # request is repeated, never turned into the default unit's.
    monkeypatch.setattr(_api_media, "_UNIT_PENDING_POLL_SECONDS", 0)
    session = _QueuedSession([_UNIT_PENDING, _UNIT_PENDING, (200, success)])
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]

    assert asyncio.run(getattr(api, method)())["ok"] is True
    assert [request["args"] for request in session.requests] == [("POST", "http://agent.local:8080" + path)] * 3


def test_a_ring_whose_unit_stays_unknown_raises_call_unit_pending(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter([0.0, 0.5, 0.99, 1.0])
    monkeypatch.setattr(_api_media, "_UNIT_PENDING_POLL_SECONDS", 0)
    monkeypatch.setattr(_api_media, "time", type("Clock", (), {"monotonic": staticmethod(lambda: next(clock))}))
    session = _QueuedSession([_UNIT_PENDING] * 4)
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]

    with pytest.raises(C300XCallUnitPendingError) as raised:
        asyncio.run(api.async_unlock_outdoor_unit())
    assert raised.value.retry_after_ms == 700
    # Asked until 0.3 s after the agent's own deadline (0.7 s), then given up.
    assert len(session.requests) == 4


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (404, '{"ok": false, "error": "unknown_unit"}', C300XUnknownUnitError),
        (409, '{"ok": false, "error": "unit_video_unsupported"}', C300XUnitVideoUnsupportedError),
    ],
)
def test_unit_errors_have_their_own_exceptions(status: int, body: str, error: type[Exception]) -> None:
    api = C300XAgentApi(
        _FakeSession(body, response_status=status), "http://agent.local:8080", "agent-token",  # type: ignore[arg-type]
    )

    with pytest.raises(error):
        asyncio.run(api.async_activate_doorbell_video(unit="21"))


def test_calls_and_outdoor_units_are_normalized() -> None:
    api = C300XAgentApi(_FakeSession(_CALLS), "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    calls = asyncio.run(api.async_calls())
    assert calls.current_call_id == "0badc0de-2"
    assert [(call.call_id, call.state, call.unit) for call in calls.calls] == [
        ("0badc0de-2", "ringing", "21"), ("0badc0de-1", "answered", None),
    ]

    units = (
        '{"ok": true, "default_unit": "20_2", "archive": "ok", "units": ['
        '{"id": "20_2", "where": "20#2", "action_where": "20", "lock_where": "20",'
        ' "name": "Gate", "source": "archive", "default": true},'
        '{"id": "21", "where": "21", "name": "", "source": "seen", "default": false},'
        '{"id": "../x", "where": "21"}, {"id": "21", "where": "21"}]}'
    )
    api = C300XAgentApi(_FakeSession(units), "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    payload = asyncio.run(api.async_outdoor_units())
    assert payload.default_unit == "20_2"
    assert [(unit.id, unit.action_where, unit.lock_where, unit.name) for unit in payload.units] == [
        ("20_2", "20", "20", "Gate"), ("21", "21", "21", ""),
    ]


def test_normalize_doorbell_call_rejects_non_object() -> None:
    with pytest.raises(C300XAgentApiResponseError):
        normalize_doorbell_call([])


def test_home_call_status_requests_authenticated_endpoint() -> None:
    session = _FakeSession(
        '{"ok": true, "available": true, "running": true, "active": true, '
        '"answered": true, "rtp_proxy": true, "target_audio_port": 41528, '
        '"rtp_packets": 3, "rtcp_packets": 1}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    status = asyncio.run(api.async_home_call_status())

    assert isinstance(status, HomeCallStatus)
    assert status["target_audio_port"] == 41528
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/calls/home/status",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }


def test_start_home_call_requests_authenticated_endpoint() -> None:
    session = _FakeSession('{"ok": true, "duration_seconds": 30}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    assert asyncio.run(api.async_start_home_call(duration_seconds=30)) == {
        "ok": True,
        "duration_seconds": 30,
    }
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/calls/home/actions/start",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }
    assert session.requests[0]["kwargs"]["json"] == {"duration_seconds": 30}


def test_stop_home_call_requests_authenticated_endpoint() -> None:
    session = _FakeSession('{"ok": true}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    assert asyncio.run(api.async_stop_home_call()) == {"ok": True}
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/calls/home/actions/stop",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }


def test_normalize_ssh_status_reads_the_running_flag() -> None:
    assert normalize_ssh_status({"enabled": True, "running": True})["running"] is True
    assert normalize_ssh_status({"enabled": False, "running": False})["enabled"] is False
    facts = {"state": None, "manager": None, "listening": None, "factory_running": None}
    for data in ({"running": "true"}, {"enabled": True}, {}):
        assert normalize_ssh_status(data) == {
            "running": None,
            "enabled": None,
            **facts,
            "raw": data,
        }

def test_normalize_ssh_status_names_who_keeps_ssh_running() -> None:
    data = {"ok": True, "enabled": True, "running": True, "state": "managed_externally",
            "listening": True, "factory_running": False, "manager": "bt_service_watchdog"}
    status = normalize_ssh_status(data)
    assert {key: status[key] for key in ("running", "state", "manager", "listening",
                                         "factory_running")} == {
        "running": True, "state": "managed_externally", "manager": "bt_service_watchdog",
        "listening": True, "factory_running": False}
    # Only known states and short names reach entity attributes.
    odd = normalize_ssh_status({**data, "state": "<b>", "manager": "../etc/passwd"})
    assert odd["state"] is None and odd["manager"] is None


def test_normalize_qml_patch_status_reads_state_and_patched() -> None:
    assert normalize_qml_patch_status({"state": "patched", "patched": True}) == {
        "available": True,
        "patched": True,
        "state": "patched",
        "core_patched": None,
        "core_state": None,
        "gui_running": None,
        "qt5_overlay": None,
        "qt5_unsupported": None,
        "home_buttons": None,
        "display_mode": None,
        "raw": {"state": "patched", "patched": True},
    }
    assert normalize_qml_patch_status({"patched": True, "qt5_overlay": "failed"})["qt5_overlay"] == "failed"
    assert normalize_qml_patch_status(
        {"ok": False, "qt5_overlay": "off", "qt5_unsupported": "display_program_unknown"}
    )["qt5_unsupported"] == "display_program_unknown"
    assert normalize_qml_patch_status({"patched": True, "start_script": "unknown"})["start_script"] == "unknown"
    # Each field is read as the agent sends it; neither is derived from the other.
    assert normalize_qml_patch_status({"state": "original"})["patched"] is None
    assert normalize_qml_patch_status({"patched": False})["state"] == "unknown"
    assert normalize_qml_patch_status({})["state"] == "unknown"
    detailed = normalize_qml_patch_status(
        {
            "state": "patched",
            "core_patched": "yes",
            "gui_running": "enabled",
        }
    )
    assert detailed["core_patched"] is True
    assert detailed["gui_running"] is True
    partial = normalize_qml_patch_status({"state": "partial", "patched": None})
    assert partial["state"] == "partial"
    assert partial["patched"] is None
    for layout in ("stock", "side_by_side"):
        assert normalize_qml_patch_status({"patched": True, "home_buttons": layout})["home_buttons"] == layout
    assert normalize_qml_patch_status({"patched": True, "home_buttons": "other"})["home_buttons"] is None
    for malformed in ([], {}, 1, True):
        assert normalize_qml_patch_status({"patched": True, "home_buttons": malformed})["home_buttons"] is None


def test_normalize_firewall_status_reads_the_patched_flag() -> None:
    assert normalize_firewall_status({"state": "patched", "patched": True, "api_port": "8091"}) == {
        "available": True,
        "state": "patched",
        "patched": True,
        "family": None,
        "exists": None,
        "api_port": 8091,
        "rtsp_port": None,
        "talkback_rtp_port": None,
        "media_ports_enabled": None,
        "changed_files": None,
        "raw": {"state": "patched", "patched": True, "api_port": "8091"},
    }
    assert normalize_firewall_status({"state": "missing", "patched": False})["patched"] is False
    assert normalize_firewall_status({"state": "partial", "patched": None})["patched"] is None
    assert normalize_firewall_status({"state": "patched"})["patched"] is None
    assert normalize_firewall_status({"api_port": "bad"})["api_port"] is None


def test_normalize_auth_config_status_accepts_camel_case_no_auth() -> None:
    assert normalize_auth_config_status({"noAuth": True})["no_auth"] is True


def test_normalize_auth_config_status_reads_only_the_agents_no_auth_key() -> None:
    assert normalize_auth_config_status({"no_auth": True})["no_auth"] is False

def test_normalize_device_user_status_is_non_sensitive() -> None:
    raw = {
        "ok": True,
        "supported": True,
        "device_domain": "private-device.example.invalid",
        "homeassistant_aor": "homeassistant-private@private-device.example.invalid",
        "route_int": "<sip:alluser@private-device.example.invalid> <sip:private>",
        "digest": "0123456789abcdef0123456789abcdef",
        "domain_present": True,
        "device_user_present": False,
        "homeassistant_user_present": True,
        "accounts_homeassistant_present": True,
        "route_int_homeassistant_present": True,
        "route_ext_homeassistant_present": False,
        "route_conf_homeassistant_present": False,
        "route_conf_is_symlink": True,
        "writable_files_present": True,
        "media_identity_available": True,
        "routes_consistent": True,
        "device_routing_supported": True,
        "device_routing_applied": True,
        "device_routing_current": None,
        "device_routing_state": "patched",
        "device_routing_error": "",
        "media_user_label_available": True,
        "media_user_label_applied": True,
        "media_user_label_state": "patched",
        "account_label": "Home Assistant Test",
        "error": "",
    }

    status = normalize_device_user_status(raw)

    assert status == {
        "available": True,
        "supported": True,
        "domain_present": True,
        "device_user_present": False,
        "homeassistant_user_present": True,
        "accounts_homeassistant_present": True,
        "route_int_homeassistant_present": True,
        "route_ext_homeassistant_present": False,
        "route_conf_homeassistant_present": False,
        "route_conf_is_symlink": True,
        "writable_files_present": True,
        "media_identity_available": True,
        "routes_consistent": True,
        "device_routing_supported": True,
        "device_routing_applied": True,
        "device_routing_current": None,
        "device_routing_state": "patched",
        "device_routing_error": None,
        "media_user_label_available": True,
        "media_user_label_applied": True,
        "media_user_label_state": "patched",
        "account_label": "Home Assistant Test",
        "error": None,
        "raw": {
            "ok": True,
            "supported": True,
            "domain_present": True,
            "device_user_present": False,
            "homeassistant_user_present": True,
            "accounts_homeassistant_present": True,
            "route_int_homeassistant_present": True,
            "route_ext_homeassistant_present": False,
            "route_conf_homeassistant_present": False,
            "route_conf_is_symlink": True,
            "writable_files_present": True,
            "media_identity_available": True,
            "routes_consistent": True,
            "device_routing_supported": True,
            "device_routing_applied": True,
            "device_routing_state": "patched",
            "device_routing_error": "",
            "media_user_label_available": True,
            "media_user_label_applied": True,
            "media_user_label_state": "patched",
            "error": "",
        },
    }
    assert "device_domain" not in status["raw"]
    assert "homeassistant_aor" not in status["raw"]
    assert "route_int" not in status["raw"]
    assert "digest" not in status["raw"]


def test_normalize_device_user_status_keeps_unavailable_unknown() -> None:
    status = normalize_device_user_status(
        {
            "ok": False,
            "status_available": False,
            "supported": True,
            "homeassistant_user_present": False,
            "media_identity_available": False,
            "routes_consistent": False,
            "error": "status_failed",
        }
    )

    assert status["available"] is False
    assert status["supported"] is True
    assert status["homeassistant_user_present"] is None
    assert status["media_identity_available"] is None
    assert status["routes_consistent"] is None
    assert status["error"] == "status_failed"


def test_answering_machine_messages_requests_authenticated_endpoint() -> None:
    session = _FakeSession(
        '{"ok": true, "available": true, "total": 1, "unread": 1, '
        '"messages": [{"id": "message_1", "read": false, "unix_time": 1710000000}]}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    assert asyncio.run(api.async_answering_machine_messages())["unread"] == 1
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/answering-machine/messages",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }


def test_answering_machine_message_video_requests_authenticated_endpoint() -> None:
    session = _FakeSession(
        response_body=b"video-bytes",
        content_type="video/x-msvideo",
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    body, content_type = asyncio.run(
        api.async_answering_machine_message_video(" message_1 ")
    )

    assert body == b"video-bytes"
    assert content_type == "video/x-msvideo"
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/answering-machine/messages/message_1/video",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }


def test_delete_answering_machine_message_requests_authenticated_endpoint() -> None:
    session = _FakeSession('{"ok": true, "deleted": true, "id": "message_1"}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    assert asyncio.run(api.async_delete_answering_machine_message("message_1"))[
        "id"
    ] == "message_1"
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/answering-machine/messages/actions/delete",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }
    assert session.requests[0]["kwargs"]["json"] == {"id": "message_1"}


def test_memos_requests_authenticated_endpoint() -> None:
    session = _FakeSession(
        '{"ok": true, "available": true, "total": 2, "text_total": 1, '
        '"voice_total": 1, "memos": []}'
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    assert asyncio.run(api.async_memos())["text_total"] == 1
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/memos",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }


def test_delete_memo_requests_authenticated_endpoint() -> None:
    session = _FakeSession('{"ok": true, "deleted": true, "id": "text/memo_1"}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    assert asyncio.run(api.async_delete_memo(" text/memo_1 "))["id"] == "text/memo_1"
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/memos/actions/delete",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }
    assert session.requests[0]["kwargs"]["json"] == {"id": "text/memo_1"}


def test_create_text_memo_during_a_call_reports_the_busy_station() -> None:
    from custom_components.bticino_c300x.api_errors import C300XStationBusyError

    def create(status: int, text: str) -> None:
        api = C300XAgentApi(
            _FakeSession(text, response_status=status),  # type: ignore[arg-type]
            "http://agent.local:8080",
            "agent-token",
        )
        asyncio.run(api.async_create_text_memo("memo"))

    with pytest.raises(C300XStationBusyError, match="station_busy"):
        create(409, '{"ok": false, "error": "station_busy"}')
    # Only this status with this code: any other refusal is the plain failure.
    for status, text in (
        (502, '{"ok": false, "error": "memo_create_refused"}'),
        (409, '{"ok": false, "error": "media_session_active"}'),
        (503, '{"ok": false, "error": "station_busy"}'),
        (409, '{"ok": false, "error": "video_activate_failed", "last_error": "station_busy"}'),
        (409, "station_busy"),
    ):
        with pytest.raises(C300XAgentApiConnectionError) as failure:
            create(status, text)
        assert type(failure.value) is C300XAgentApiConnectionError, (status, text)


def test_create_text_memo_requests_authenticated_endpoint() -> None:
    session = _FakeSession('{"ok": true, "created": true, "id": "text/memo_2"}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    assert asyncio.run(api.async_create_text_memo("Grüße\r\nTest", read=True))[
        "id"
    ] == "text/memo_2"
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/memos/text/actions/create",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }
    assert session.requests[0]["kwargs"]["json"] == {
        "text_b64": "R3LDvMOfZQpUZXN0",
        "read": True,
    }


def test_normalize_text_memo_text_validates_content() -> None:
    assert normalize_text_memo_text(" a\r\nb ") == " a\nb "
    with pytest.raises(C300XAgentApiResponseError):
        normalize_text_memo_text("   ")
    with pytest.raises(C300XAgentApiResponseError):
        normalize_text_memo_text("a" * 513)
    with pytest.raises(C300XAgentApiResponseError):
        normalize_text_memo_text("bad\x00text")


def test_activations_requests_authenticated_endpoint() -> None:
    session = _FakeSession(
        '{"ok": true, "supported": true, "count": 2, "items": ['
        '{"id": "front_lock", "name": "Front lock", "type": "lock", '
        '"address": "20", "source": "config", "executable": true},'
        '{"id": "unsafe/path", "name": "Unsafe", "executable": true}'
        "]}"
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    activations = asyncio.run(api.async_activations())

    assert activations["supported"] is True
    # The items Home Assistant can use: the malformed one is not counted.
    assert activations["count"] == 1
    assert activations["items"] == [
        {
            "id": "front_lock",
            "name": "Front lock",
            "type": "lock",
            "address_mode": "manual",
            "address": "20",
            "source": "config",
            "executable": True,
            "unit": None,
        }
    ]
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/activations",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }


def test_run_device_activation_uses_safe_post_path() -> None:
    session = _FakeSession('{"ok": true, "id": "front_lock"}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    assert asyncio.run(api.async_run_device_activation(" front_lock "))["id"] == (
        "front_lock"
    )
    assert session.requests[0]["args"] == (
        "POST",
        "http://agent.local:8080/api/v1/activations/front_lock/actions/run",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }


def test_memo_audio_requests_authenticated_endpoint() -> None:
    session = _FakeSession(response_body=b"RIFF....WAVE", content_type="audio/wav")
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    content, content_type = asyncio.run(api.async_memo_audio(" voice/memo_1 "))

    assert content == b"RIFF....WAVE"
    assert content_type == "audio/wav"
    assert session.requests[0]["args"] == (
        "GET",
        "http://agent.local:8080/api/v1/memos/voice/memo_1/audio",
    )
    assert session.requests[0]["kwargs"]["headers"] == {
        "Authorization": "Bearer agent-token",
    }


def test_normalize_memo_id_rejects_paths_or_unknown_kind() -> None:
    assert normalize_memo_id("voice/memo-1") == "voice/memo-1"
    for value in ("", "memo_1", "text/../memo", "video/memo_1", "text/memo/1"):
        with pytest.raises(C300XAgentApiResponseError):
            normalize_memo_id(value)


@pytest.mark.parametrize(
    ("normalizer", "message"),
    [
        (normalize_doorbell_video, "doorbell video"),
        (normalize_doorbell_call, "doorbell call"),
        (normalize_home_call, "home call"),
        (normalize_activations, "activations"),
        (normalize_system_metrics, "system metrics"),
        (normalize_agent_diagnostics, "diagnostics"),
        (normalize_device_user_status, "device user status"),
        (normalize_auth_config_status, "auth config"),
        (normalize_ssh_status, "SSH status"),
        (normalize_qml_patch_status, "Display patch status"),
        (normalize_firewall_status, "firewall status"),
        (normalize_mqtt_status, "MQTT status"),
        (normalize_legacy_mqtt_status, "legacy MQTT status"),
        (normalize_smartphone_forwarding, "smartphone-forwarding"),
        (normalize_ringer, "ringer"),
        (normalize_answering_machine, "answering-machine"),
        (normalize_answering_machine_messages, "answering-machine messages"),
        (normalize_memos, "memos"),
    ],
)
def test_normalizers_reject_non_object_payloads(
    normalizer: Callable[[object], object],
    message: str,
) -> None:
    with pytest.raises(C300XAgentApiResponseError, match=message):
        normalizer([])


def test_normalize_video_message_id_rejects_paths() -> None:
    assert normalize_video_message_id("message-1_2") == "message-1_2"
    for value in ("", "../message_1", "message/1", "message 1"):
        with pytest.raises(C300XAgentApiResponseError):
            normalize_video_message_id(value)


def test_normalize_smartphone_forwarding_mode_accepts_known_values() -> None:
    assert normalize_smartphone_forwarding_mode(" Enabled ") == "enabled"


@pytest.mark.parametrize("http_status,error", [(500, "ringer_unavailable"), (409, "ringer_gui_busy")])
def test_ringer_status_falls_back_to_state_endpoint(http_status: int, error: str) -> None:
    session = _QueuedSession(
        [
            (http_status, json.dumps({"error": error})),
            (200, '{"state": {"ringer_muted": true, "ringer_volume": 3}}'),
        ]
    )
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    status = asyncio.run(api.async_ringer_status())
    assert status["muted"] is True
    assert status["volume"] == 3
    assert [request["args"] for request in session.requests] == [
        ("GET", "http://agent.local:8080/api/v1/ringer"),
        ("GET", "http://agent.local:8080/api/v1/state"),
    ]


def test_answering_machine_status_reports_agent_errors() -> None:
    session = _QueuedSession([(500, '{"error": "answering_machine_unavailable"}')])
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )

    with pytest.raises(C300XAgentApiError):
        asyncio.run(api.async_answering_machine_status())
    assert [request["args"] for request in session.requests] == [
        ("GET", "http://agent.local:8080/api/v1/answering-machine"),
    ]


def test_ringer_and_answering_machine_setters_post_payloads() -> None:
    api = C300XAgentApi(
        _FakeSession(),  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
    )
    calls: list[tuple[str, str, dict[str, object]]] = []

    async def request_json(
        method: str,
        path: str,
        **request_kwargs: object,
    ) -> dict[str, object]:
        calls.append((method, path, request_kwargs))
        if path == "/api/v1/ringer":
            payload = request_kwargs["json_data"]  # type: ignore[index]
            return {
                key: payload[key]  # type: ignore[index]
                for key in ("muted", "volume")
                if key in payload
            }
        return {"enabled": request_kwargs["json_data"]["enabled"]}  # type: ignore[index]

    api._request_json = request_json  # type: ignore[method-assign]

    assert asyncio.run(api.async_set_ringer_muted(True))["muted"] is True
    assert asyncio.run(api.async_set_ringer_volume(3))["volume"] == 3
    assert asyncio.run(api.async_set_answering_machine_enabled(False))[
        "enabled"
    ] is False
    assert calls == [
        ("POST", "/api/v1/ringer", {"json_data": {"muted": True}, "request_timeout": 15.0}),
        # A volume waits as long as a mute: the agent takes both the same way.
        ("POST", "/api/v1/ringer", {"json_data": {"volume": 3}, "request_timeout": 15.0}),
        ("POST", "/api/v1/answering-machine", {"json_data": {"enabled": False}}),
    ]


def test_normalize_stair_light_address_accepts_address() -> None:
    assert normalize_stair_light_address("10") == "10"
    assert normalize_stair_light_address("20#1") == "20#1"


def test_normalize_stair_light_address_rejects_raw_command() -> None:
    with pytest.raises(C300XAgentApiResponseError):
        normalize_stair_light_address("*8*21*10##")


def test_normalize_activation_id_rejects_paths_or_raw_commands() -> None:
    assert normalize_activation_id("scene_1") == "scene_1"
    for value in ("", "../scene", "scene/1", "*8*21*10##"):
        with pytest.raises(C300XAgentApiResponseError):
            normalize_activation_id(value)


def test_normalize_activations_hides_incomplete_or_invalid_items() -> None:
    assert normalize_activations(
        {
            "ok": True,
            "enabled": True,
            "supported": True,
            "items": [
                [],
                {"id": "scene_1", "name": "", "type": "scenario", "source": "config", "executable": True},
                {"id": "broken/path", "name": "Broken", "source": "config", "executable": True},
                # Sources other than the two the agent has are not taken.
                {"id": "old_lock", "name": "Old", "type": "lock", "source": "device", "executable": True},
                {
                    "id": "unknown",
                    "name": "Unknown",
                    "type": "bad",
                    "addressMode": "bad",
                    "source": "station",
                    "unit": "../20",
                },
            ],
        }
    ) == {
        "enabled": True,
        "supported": True,
        "auto_discover": False,
        "station": None,
        "count": 2,
        "items": [
            {
                "id": "scene_1",
                # No name is made up: Home Assistant names an item without one.
                "name": "",
                "type": "scenario",
                "address_mode": "manual",
                "address": None,
                "source": "config",
                "executable": True,
                "unit": None,
            },
            {
                "id": "unknown",
                "name": "Unknown",
                "type": "unknown",
                "address_mode": "manual",
                "address": None,
                "source": "station",
                "executable": False,
                "unit": None,
            },
        ],
    }


def test_normalize_activations_reads_the_station_items_of_agent_api_2() -> None:
    """The documented answer: configured items, then the station's from its archive."""

    answer = {
        "ok": True, "enabled": True, "supported": True, "auto_discover": True,
        "station": "ok", "count": 3,
        "items": [
            {"id": "gate", "name": "Gate", "type": "actuator", "addressMode": "manual",
             "address": "25", "source": "config", "executable": True, "unit": None},
            {"id": "station_lock_21", "name": "Garden lock", "type": "lock", "addressMode": "manual",
             "address": "21", "source": "station", "executable": True, "unit": "21"},
            {"id": "station_stair_light", "name": "Stairs", "type": "stair_light",
             "addressMode": "manual", "address": "11", "source": "station", "executable": True,
             "unit": None},
        ],
    }
    result = normalize_activations(answer)
    assert {key: result[key] for key in ("enabled", "supported", "auto_discover", "station", "count")} == {
        "enabled": True, "supported": True, "auto_discover": True, "station": "ok", "count": 3,
    }
    assert [(item["id"], item["type"], item["source"], item["unit"]) for item in result["items"]] == [
        ("gate", "actuator", "config", None),
        ("station_lock_21", "lock", "station", "21"),
        ("station_stair_light", "stair_light", "station", None),
    ]
    for station in ("empty", "missing", "unreadable", None):
        assert normalize_activations({**answer, "station": station})["station"] == station
    assert normalize_activations({**answer, "station": "bogus"})["station"] is None


def test_normalize_doorbell_video_from_agent_bridge() -> None:
    assert normalize_doorbell_video(
        {
            "available": True,
            "window_available": False,
            "stream_path": "/doorbell-video",
            "audio_stream_path": "/doorbell",
            "recorder_stream_path": "/doorbell-recorder",
            "bridge": {
                "enabled": True,
                "running": True,
                "device_audio_codec": "pcmu",
                "audio_codec": "PCMU/8000",
                "talkback_supported": True,
                "talkback_payload_type": 0,
            },
        }
    ) == {
        "available": True,
        "window_available": False,
        "stream_path": "/doorbell-video",
        "audio_stream_path": "/doorbell",
        "recorder_stream_path": "/doorbell-recorder",
        "media_owner": "unknown",
        "external_media_active": False,
        "external_owner": None,
        "last_block_reason": None,
        "bridge": {
            "enabled": True,
            "running": True,
            "device_audio_codec": "pcmu",
            "audio_codec": "PCMU/8000",
            "talkback_supported": True,
            "talkback_payload_type": 0,
        },
        "raw": {
            "available": True,
            "window_available": False,
            "stream_path": "/doorbell-video",
            "audio_stream_path": "/doorbell",
            "recorder_stream_path": "/doorbell-recorder",
            "bridge": {
                "enabled": True,
                "running": True,
                "device_audio_codec": "pcmu",
                "audio_codec": "PCMU/8000",
                "talkback_supported": True,
                "talkback_payload_type": 0,
            },
        },
    }


def test_normalize_doorbell_video_trusts_agent_window_available_field() -> None:
    status = normalize_doorbell_video(
        {
            "available": True,
            "window_available": False,
            "stream_path": "/doorbell-video",
            "audio_stream_path": "/doorbell",
            "bridge": {
                "media_owner": "ring",
                "ring_call_active": True,
                "ring_media_active": False,
            },
        }
    )

    assert status["window_available"] is False
    assert status["media_owner"] == "ring"


def test_normalize_home_call_from_agent_status() -> None:
    assert normalize_home_call(
        {
            "available": True,
            "running": True,
            "active": True,
            "answered": True,
            "rtp_proxy": True,
            "target_audio_port": 41528,
            "rtp_packets": 5,
            "rtcp_packets": 2,
            "max_duration_seconds": 3600,
            "last_error": None,
        }
    ) == {
        "available": True,
        "running": True,
        "active": True,
        "answered": True,
        "rtp_proxy": True,
        "target_audio_port": 41528,
        "rtp_packets": 5,
        "rtcp_packets": 2,
        "max_duration_seconds": 3600,
        "last_error": None,
        "raw": {
            "available": True,
            "running": True,
            "active": True,
            "answered": True,
            "rtp_proxy": True,
            "target_audio_port": 41528,
            "rtp_packets": 5,
            "rtcp_packets": 2,
            "max_duration_seconds": 3600,
            "last_error": None,
        },
    }


_METRICS_SAMPLE = {
    "instance_id": "a" * 32,
    "sample_sequence": 1,
    "sample_age_ms": 0,
    "sample_interval_ms": 30000,
    "sample_interval_seconds": 30,
    "heartbeat_seconds": 600,
}


def test_normalize_system_metrics_accepts_missing_temperature() -> None:
    assert normalize_system_metrics(
        {
            "cpu_count": "2",
            "cpu_usage_percent": "3.5",
            "load_1m": "0.1",
            "load_5m": 0.2,
            "load_15m": 0.3,
            "load_1m_percent": "5.0",
            "load_5m_percent": 10.0,
            "load_15m_percent": 15.0,
            "memory_total_kb": "262144",
            "memory_available_kb": 196608,
            "memory_used_kb": 65536,
            "memory_usage_percent": "25.0",
            "temperature_c": None,
            **_METRICS_SAMPLE,
        }
    ) == {
        "cpu_count": 2,
        "cpu_usage_percent": 3.5,
        "load_1m": 0.1,
        "load_5m": 0.2,
        "load_15m": 0.3,
        "load_1m_percent": 5.0,
        "load_5m_percent": 10.0,
        "load_15m_percent": 15.0,
        "memory_total_kb": 262144,
        "memory_available_kb": 196608,
        "memory_used_kb": 65536,
        "memory_usage_percent": 25.0,
        "temperature_c": None,
        "temperature_source": None,
        "flash_written_bytes": None,
        "flash_written_since_agent_start_bytes": None,
        "overlay_ram_bytes": None,
        "boot_time": None,
        "wifi_connected": None,
        "wifi_power_save": None,
        "wifi_signal_dbm": None,
        "wifi_tx_bitrate_mbps": None,
        "wifi_rx_bitrate_mbps": None,
        "wifi_frequency_mhz": None,
        **_METRICS_SAMPLE,
        "raw": {
            "cpu_count": "2",
            "cpu_usage_percent": "3.5",
            "load_1m": "0.1",
            "load_5m": 0.2,
            "load_15m": 0.3,
            "load_1m_percent": "5.0",
            "load_5m_percent": 10.0,
            "load_15m_percent": 15.0,
            "memory_total_kb": "262144",
            "memory_available_kb": 196608,
            "memory_used_kb": 65536,
            "memory_usage_percent": "25.0",
            "temperature_c": None,
            **_METRICS_SAMPLE,
        },
    }


def test_normalize_system_metrics_keeps_flash_writes_and_overlay_memory() -> None:
    metrics = normalize_system_metrics(
        {
            "flash_written_bytes": 33592320,
            "flash_written_since_agent_start_bytes": 1048576,
            "overlay_ram_bytes": 13922304,
            **_METRICS_SAMPLE,
        }
    )

    assert metrics["flash_written_bytes"] == 33592320
    assert metrics["flash_written_since_agent_start_bytes"] == 1048576
    assert metrics["overlay_ram_bytes"] == 13922304


def test_normalize_system_metrics_keeps_the_station_boot_time() -> None:
    assert normalize_system_metrics({"boot_time": 1797606177, **_METRICS_SAMPLE})["boot_time"] == 1797606177


def test_normalize_system_metrics_rejects_invalid_values() -> None:
    with pytest.raises(C300XAgentApiResponseError):
        normalize_system_metrics({"load_1m": "busy"})


def test_normalize_agent_diagnostics_removes_unusable_values() -> None:
    normalized = normalize_agent_diagnostics(
        {
            "agent_write_count": "2",
            "last_write_at": "1770000000",
            "last_write_reason": " updated ",
            "last_write_class": "config",
            "qml_patch_last_action": "",
            "loop_iterations": "10",
            "poll_wakeups": "4",
            "accepted_clients": "3",
            "last_wake_reason": " api ",
            "last_poll_timeout_ms": "5000",
            "last_poll_count": "6",
            "open_fd_count": "9",
            "agent_init_script_present": True,
            "agent_init_link_ok": False,
            "agent_started_after_boot_seconds": "21",
            "subscription_count": "1",
            "recent_event_count": "4",
            "recent_event_capacity": "16",
            "display_bridge_registered": True,
            "display_bridge_disabled": False,
            "home_assistant_connected_this_run": True,
            "home_assistant_last_seen_at": "1770000010",
            "ui_event_revision": "7",
            "ui_event_waiters": "2",
            "ui_event_waiter_capacity": "4",
            "ui_event_waiter_overflows": "1",
            "video_running": True,
            "video_rtsp_server_running": True,
            "video_media_starting": False,
            "video_call_active": True,
            "video_clients": "1",
            "video_bridge_running": True,
            "video_bridge_media_active": True,
            "video_bridge_stop_in_progress": False,
            "video_bridge_open_fds": "5",
            "video_bridge_active_threads": "2",
            "ring_receiver_running": True,
            "ring_registered": True,
            "ring_call_active": False,
            "ring_media_active": False,
            "home_call_running": False,
            "home_call_active": False,
            "flexisip_backup_available": True,
            "flexisip_restart_marker": False,
            "flexisip_backup_marker": True,
            "flexisip_reference_state": "original",
        }
    )

    assert normalized["agent_write_count"] == 2
    assert normalized["last_write_at"] == 1770000000
    assert normalized["last_write_reason"] == "updated"
    assert normalized["last_write_class"] == "config"
    assert normalized["qml_patch_last_action"] is None
    assert normalized["loop_iterations"] == 10
    assert normalized["poll_wakeups"] == 4
    assert normalized["accepted_clients"] == 3
    assert normalized["last_wake_reason"] == "api"
    assert normalized["last_poll_timeout_ms"] == 5000
    assert normalized["last_poll_count"] == 6
    assert normalized["open_fd_count"] == 9
    assert normalized["agent_init_script_present"] is True
    assert normalized["agent_init_link_ok"] is False
    assert normalized["agent_started_after_boot_seconds"] == 21
    assert normalized["subscription_count"] == 1
    assert normalized["recent_event_count"] == 4
    assert normalized["recent_event_capacity"] == 16
    assert normalized["display_bridge_registered"] is True
    assert normalized["display_bridge_disabled"] is False
    assert normalized["home_assistant_connected_this_run"] is True
    assert normalized["home_assistant_last_seen_at"] == 1770000010
    assert normalized["ui_event_revision"] == 7
    assert normalized["ui_event_waiters"] == 2
    assert normalized["ui_event_waiter_capacity"] == 4
    assert normalized["ui_event_waiter_overflows"] == 1
    assert normalized["video_running"] is True
    assert normalized["video_rtsp_server_running"] is True
    assert normalized["video_media_starting"] is False
    assert normalized["video_call_active"] is True
    assert normalized["video_clients"] == 1
    assert normalized["video_bridge_running"] is True
    assert normalized["video_bridge_media_active"] is True
    assert normalized["video_bridge_stop_in_progress"] is False
    assert normalized["video_bridge_open_fds"] == 5
    assert normalized["video_bridge_active_threads"] == 2
    assert normalized["ring_receiver_running"] is True
    assert normalized["ring_registered"] is True
    assert normalized["ring_call_active"] is False
    assert normalized["ring_media_active"] is False
    assert normalized["home_call_running"] is False
    assert normalized["home_call_active"] is False
    assert normalized["flexisip_backup_available"] is True
    assert normalized["flexisip_restart_marker"] is False
    assert normalized["flexisip_backup_marker"] is True
    assert normalized["flexisip_reference_state"] == "original"


def test_normalize_smartphone_forwarding() -> None:
    assert normalize_smartphone_forwarding({"mode": "2", "raw": "*#8**37*2##"}) == {
        "mode": 2,
        "state": "blocked",
        "raw": "*#8**37*2##",
    }


def test_normalize_smartphone_forwarding_from_agent_command_response() -> None:
    assert normalize_smartphone_forwarding({"mode": "blocked", "raw": "*x##"}) == {
        "mode": 2,
        "state": "blocked",
        "raw": "*x##",
    }


def test_normalize_smartphone_forwarding_from_unprovisioned_agent_response() -> None:
    assert normalize_smartphone_forwarding(
        {"mode": "unprovisioned", "raw": "*#8**37*3##"}
    ) == {
        "mode": 3,
        "state": "unprovisioned",
        "raw": "*#8**37*3##",
    }


def test_normalize_smartphone_forwarding_accepts_the_agents_own_unknown_answer() -> None:
    body = {"ok": True, "mode": None, "status": "unknown", "raw": "*#*0##"}

    assert normalize_smartphone_forwarding(body) == {"mode": None, "state": "unknown", "raw": body}


def test_normalize_smartphone_forwarding_mode_rejects_unknown_mode() -> None:
    with pytest.raises(C300XAgentApiResponseError):
        normalize_smartphone_forwarding_mode("unknown")
    with pytest.raises(C300XAgentApiResponseError):
        normalize_smartphone_forwarding_mode("unprovisioned")


def test_normalize_smartphone_forwarding_rejects_missing_mode() -> None:
    with pytest.raises(C300XAgentApiResponseError):
        normalize_smartphone_forwarding({})


def test_normalize_ringer_from_agent_state() -> None:
    assert normalize_ringer({"state": {"ringer_muted": True, "ringer_volume": 10}}) == {
        "muted": True,
        "volume": 10,
        "raw": {"state": {"ringer_muted": True, "ringer_volume": 10}},
    }


def test_normalize_ringer_from_command_response() -> None:
    assert normalize_ringer(
        {"muted": False, "volume": "5", "raw": "*#8**33*1##"}
    ) == {
        "muted": False,
        "volume": 5,
        "raw": "*#8**33*1##",
    }


def test_normalize_ringer_reads_only_booleans() -> None:
    assert normalize_ringer({"state": {"ringer_muted": "off"}}) == {
        "muted": None,
        "raw": {"state": {"ringer_muted": "off"}},
    }
    assert normalize_ringer({"muted": "muted"}) == {
        "muted": None,
        "raw": {"muted": "muted"},
    }

def test_normalize_ringer_accepts_unknown_state() -> None:
    assert normalize_ringer({"muted": None, "volume": "not-a-volume", "raw": "state"}) == {
        "muted": None,
        "volume": None,
        "raw": "state",
    }


def test_normalize_ringer_rejects_volume_outside_device_scale() -> None:
    assert normalize_ringer({"muted": False, "volume": 11}) == {
        "muted": False,
        "volume": None,
        "raw": {"muted": False, "volume": 11},
    }


def test_normalize_answering_machine_from_command_response() -> None:
    assert normalize_answering_machine({"enabled": False, "raw": "*#8**40*0*0##"}) == {
        "enabled": False,
        "greeting_message_enabled": None,
        "raw": "*#8**40*0*0##",
    }
    assert normalize_answering_machine({"enabled": "disabled"}) == {
        "enabled": None,
        "greeting_message_enabled": None,
        "raw": {"enabled": "disabled"},
    }


def test_normalize_answering_machine_keeps_greeting_status() -> None:
    assert normalize_answering_machine(
        {
            "enabled": True,
            "greeting_message_enabled": False,
            "raw": "*#8**40*1*0*0153*1*25##",
        }
    ) == {
        "enabled": True,
        "greeting_message_enabled": False,
        "raw": "*#8**40*1*0*0153*1*25##",
    }


def test_normalize_answering_machine_accepts_unknown_state() -> None:
    assert normalize_answering_machine({"enabled": None}) == {
        "enabled": None,
        "greeting_message_enabled": None,
        "raw": {"enabled": None},
    }


def test_normalize_answering_machine_messages() -> None:
    assert normalize_answering_machine_messages(
        {
            "available": True,
            "total": "2",
            "unread": "1",
            "read": 1,
            "newest_at": "2024-03-09T16:02:00.000Z",
            "messages": [
                {
                    "id": "message_2",
                    "read": True,
                    "date": "09/03/2024",
                    "unix_time": "1710000120",
                    "iso_time": "2024-03-09T16:02:00.000Z",
                    "has_thumbnail": False,
                    "has_video": True,
                    "media_mime_type": "video/x-msvideo",
                    "media_size": "42",
                }
            ],
        }
    ) == {
        "available": True,
        "total": 2,
        "unread": 1,
        "read": 1,
        "newest_at": "2024-03-09T16:02:00.000Z",
        "messages": [
            {
                "id": "message_2",
                "read": True,
                "date": "09/03/2024",
                "unix_time": 1710000120,
                "iso_time": "2024-03-09T16:02:00.000Z",
                "has_thumbnail": False,
                "has_video": True,
                "media_mime_type": "video/x-msvideo",
                "media_size": 42,
            }
        ],
        "raw": {
            "available": True,
            "total": "2",
            "unread": "1",
            "read": 1,
            "newest_at": "2024-03-09T16:02:00.000Z",
            "messages": [
                {
                    "id": "message_2",
                    "read": True,
                    "date": "09/03/2024",
                    "unix_time": "1710000120",
                    "iso_time": "2024-03-09T16:02:00.000Z",
                    "has_thumbnail": False,
                    "has_video": True,
                    "media_mime_type": "video/x-msvideo",
                    "media_size": "42",
                }
            ],
        },
    }


def test_normalize_answering_machine_messages_drops_invalid_entries() -> None:
    assert normalize_answering_machine_messages(
        {"messages": [[], {"id": ""}, {"id": "message_1"}]}
    ) == {
        "available": True,
        "total": 1,
        "unread": 0,
        "read": 0,
        "newest_at": None,
        "messages": [
            {
                "id": "message_1",
                "read": None,
                "date": None,
                "unix_time": None,
                "iso_time": None,
                "has_thumbnail": False,
                "has_video": False,
                "media_mime_type": None,
                "media_size": None,
            }
        ],
        "raw": {"messages": [[], {"id": ""}, {"id": "message_1"}]},
    }


def test_normalize_memos() -> None:
    assert normalize_memos(
        {
            "available": True,
            "total": "2",
            "text_total": "1",
            "voice_total": "1",
            "unread": "2",
            "read": 0,
            "newest_at": "2024-03-09T16:02:00Z",
            "memos": [
                {
                    "id": "text/memo_1",
                    "kind": "text",
                    "read": False,
                    "date": "09/03/2024",
                    "unix_time": "1710000120",
                    "iso_time": "2024-03-09T16:02:00Z",
                    "has_text": True,
                    "has_audio": False,
                    "text": "local memo",
                    "text_truncated": False,
                },
                {
                    "id": "voice/memo_1",
                    "kind": "voice",
                    "read": False,
                    "has_text": False,
                    "has_audio": True,
                    "audio_mime_type": "audio/wav",
                    "audio_size": "12",
                },
            ],
        }
    ) == {
        "available": True,
        "total": 2,
        "text_total": 1,
        "voice_total": 1,
        "unread": 2,
        "read": 0,
        "newest_at": "2024-03-09T16:02:00Z",
        "memos": [
            {
                "id": "text/memo_1",
                "kind": "text",
                "read": False,
                "date": "09/03/2024",
                "unix_time": 1710000120,
                "iso_time": "2024-03-09T16:02:00Z",
                "has_text": True,
                "has_audio": False,
                "audio_mime_type": None,
                "audio_size": None,
                "text": "local memo",
                "text_truncated": False,
            },
            {
                "id": "voice/memo_1",
                "kind": "voice",
                "read": False,
                "date": None,
                "unix_time": None,
                "iso_time": None,
                "has_text": False,
                "has_audio": True,
                "audio_mime_type": "audio/wav",
                "audio_size": 12,
                "text": None,
                "text_truncated": False,
            },
        ],
        "raw": {
            "available": True,
            "total": "2",
            "text_total": "1",
            "voice_total": "1",
            "unread": "2",
            "read": 0,
            "newest_at": "2024-03-09T16:02:00Z",
            "memos": [
                {
                    "id": "text/memo_1",
                    "kind": "text",
                    "read": False,
                    "date": "09/03/2024",
                    "unix_time": "1710000120",
                    "iso_time": "2024-03-09T16:02:00Z",
                    "has_text": True,
                    "has_audio": False,
                    "text": "local memo",
                    "text_truncated": False,
                },
                {
                    "id": "voice/memo_1",
                    "kind": "voice",
                    "read": False,
                    "has_text": False,
                    "has_audio": True,
                    "audio_mime_type": "audio/wav",
                    "audio_size": "12",
                },
            ],
        },
    }


def test_normalize_memos_drops_invalid_entries_and_keeps_the_agents_totals() -> None:
    assert normalize_memos(
        {
            "total": 1,
            "text_total": 1,
            "voice_total": 0,
            "memos": [
                [],
                {"id": "", "kind": "text"},
                {"id": "video/memo_1", "kind": "video"},
                {"id": "text/memo_1", "kind": "text"},
            ]
        }
    ) == {
        "available": True,
        "total": 1,
        "text_total": 1,
        "voice_total": 0,
        "unread": 0,
        "read": 0,
        "newest_at": None,
        "memos": [
            {
                "id": "text/memo_1",
                "kind": "text",
                "read": None,
                "date": None,
                "unix_time": None,
                "iso_time": None,
                "has_text": False,
                "has_audio": False,
                "audio_mime_type": None,
                "audio_size": None,
                "text": None,
                "text_truncated": False,
            }
        ],
        "raw": {
            "total": 1,
            "text_total": 1,
            "voice_total": 0,
            "memos": [
                [],
                {"id": "", "kind": "text"},
                {"id": "video/memo_1", "kind": "video"},
                {"id": "text/memo_1", "kind": "text"},
            ],
        },
    }


def test_request_json_rejects_oversized_response_via_content_length(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "custom_components.bticino_c300x._api_core._MAX_JSON_RESPONSE_BYTES", 8
    )
    session = _FakeSession(response_text='{"value": "far too long to fit in eight"}')
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")

    with pytest.raises(C300XAgentApiResponseError, match="too large"):
        asyncio.run(api._request_json("GET", "/api/v1/state"))


@pytest.mark.parametrize("length", [None, _CONTENT_LENGTH_AUTO])
@pytest.mark.parametrize("status", [200, 500])
def test_media_responses_and_errors_are_size_bounded(monkeypatch, length, status):
    monkeypatch.setattr(
        "custom_components.bticino_c300x._api_core._MAX_MEDIA_RESPONSE_BYTES", 8
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x._api_core._MAX_JSON_RESPONSE_BYTES", 8
    )
    session = _FakeSession(
        response_status=status, response_body=b"x" * 9, response_content_length=length
    )
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")
    with pytest.raises(C300XAgentApiResponseError, match="too large"):
        asyncio.run(api._request_bytes("GET", "/api/v1/test.bin"))


def test_request_json_rejects_oversized_response_via_read_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        "custom_components.bticino_c300x._api_core._MAX_JSON_RESPONSE_BYTES", 8
    )
    # content_length withheld (e.g. chunked) -> the bounded read must reject it.
    session = _FakeSession(
        response_text='{"value": "far too long to fit in eight"}',
        response_content_length=None,
    )
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")

    with pytest.raises(C300XAgentApiResponseError, match="too large"):
        asyncio.run(api._request_json("GET", "/api/v1/state"))


@pytest.mark.parametrize("dots", [".", "..", "...", "......"])
def test_an_id_of_only_dots_is_never_a_message_or_memo_id(dots):
    """A dot segment is resolved by the HTTP client and would name another endpoint.

    ``messages/../video`` becomes ``video`` before it is sent, so the request
    would reach a route the id never meant to select.
    """

    with pytest.raises(C300XAgentApiResponseError):
        normalize_video_message_id(dots)
    with pytest.raises(C300XAgentApiResponseError):
        normalize_memo_id(f"voice/{dots}")
    with pytest.raises(C300XAgentApiResponseError):
        normalize_memo_id(f"text/{dots}")


@pytest.mark.parametrize("message_id", ["20260101-1200.mp4", "a.b", "..a", "a..", "x" * 64])
def test_ordinary_message_and_memo_ids_stay_valid(message_id):
    assert normalize_video_message_id(message_id) == message_id
    assert normalize_memo_id(f"voice/{message_id}") == f"voice/{message_id}"


@pytest.mark.parametrize("call", [
    lambda api: api.async_qml_patch_status(),
    lambda api: api.async_firewall_status(),
    lambda api: api.async_apply_firewall(),
    lambda api: api.async_restore_firewall(),
    lambda api: api.async_ipv6_firewall_status(),
    lambda api: api.async_apply_ipv6_firewall(),
    lambda api: api.async_restore_ipv6_firewall(),
])
@pytest.mark.parametrize(("configured", "expected"), [(5.0, 15.0), (30.0, 30.0)])
def test_script_backed_maintenance_requests_outlast_the_agent_script(
    call, configured, expected
) -> None:
    # The agent answers these after running a script it gives 10 s (a GUI
    # restart has the longer write timeout, see above). With the 5 s default
    # the request gave up while the script was still running and an agent
    # update reported a failure that a second try did not show.
    session = _FakeSession('{"ok": true, "patched": true, "state": "patched"}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
        timeout=configured,
    )

    asyncio.run(call(api))

    assert session.requests[0]["kwargs"]["timeout"] == expected


@pytest.mark.parametrize(("configured", "expected"), [(5.0, 30.0), (45.0, 45.0)])
def test_gui_reload_request_outlasts_the_restart_the_agent_lets_finish(configured, expected) -> None:
    # Past its 10 s the reload script gets SIGTERM and 15 s to finish the
    # restart; the agent answers only then. A 15 s wait gave up before that
    # and reported a timeout instead of the agent's ``reload_failed``.
    session = _FakeSession('{"ok": true, "action": "reload_gui"}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
        timeout=configured,
    )

    asyncio.run(api.async_reload_gui())

    assert session.requests[0]["kwargs"]["timeout"] == expected


@pytest.mark.parametrize("method,kwargs,path", [
    ("async_apply_qml_patch", {"dynamic_homepage": True}, "apply"),
    ("async_apply_qml_core_patch", {}, "apply-core"),
    ("async_restore_qml_patch", {}, "restore"),
])
@pytest.mark.parametrize(("configured", "expected"), [(5.0, 50.0), (45.0, 50.0), (60.0, 60.0)])
def test_qml_write_requests_outlast_native_rollback_deadline(method, kwargs, path, configured, expected):
    session = _FakeSession('{"ok": true, "patched": true, "state": "patched"}')
    api = C300XAgentApi(
        session,  # type: ignore[arg-type]
        "http://agent.local:8080",
        "agent-token",
        maintenance_token="maintenance-token",
        timeout=configured,
    )

    asyncio.run(getattr(api, method)(**kwargs))

    assert len(session.requests) == 1
    assert session.requests[0]["kwargs"]["timeout"] == expected
    assert session.requests[0]["args"] == (
        "POST", f"http://agent.local:8080/api/v1/maintenance/qml-patch/actions/{path}"
    )


@pytest.mark.parametrize(
    ("body", "unregistered"),
    [
        ('{"ok":false,"error":"device_user_update_failed","detail":"device_domain_missing"}', True),
        ('{"ok":false,"error":"device_user_update_failed","detail":"write_failed"}', False),
        ("not json", False),
    ],
)
def test_a_device_without_sip_domain_is_reported_as_not_registered(body, unregistered) -> None:
    from custom_components.bticino_c300x.api_errors import (
        C300XAgentApiConnectionError,
        C300XDeviceNotRegisteredError,
    )

    api = C300XAgentApi(object(), "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    with pytest.raises(C300XAgentApiConnectionError) as raised:
        api._raise_for_agent_status(500, body, "/api/v1/maintenance/device-user/actions/ensure-homeassistant")
    assert isinstance(raised.value, C300XDeviceNotRegisteredError) is unregistered


def test_writes_that_restart_the_device_wait_for_the_ssh_start_before_it() -> None:
    # The agent starts SSH first and gives that up to 60 s; the write succeeded meanwhile.
    api, session = _audio_codec_api('{"ok": true, "supported": true}')
    asyncio.run(api.async_camera_quality())
    asyncio.run(api.async_camera_quality(fps=20))
    asyncio.run(api.async_apply_audio_codec())
    asyncio.run(api.async_restore_audio_codec())
    timeouts = [request["kwargs"]["timeout"] for request in session.requests]
    assert timeouts[0] < 60 and timeouts[1:] == [75.0, 75.0, 75.0]


def test_reboot_and_removal_wait_for_the_ssh_start_before_them() -> None:
    api, session = _audio_codec_api('{"ok": true, "scheduled": true}')
    asyncio.run(api.async_reboot())
    asyncio.run(api.async_remove_agent())
    assert [request["kwargs"]["timeout"] for request in session.requests] == [75.0, 75.0]


def test_a_call_id_of_another_unit_is_refused_for_a_unit_target() -> None:
    # 0badc0de-2 is unit 21's call; 0badc0de-1 has no unit yet.
    for call_id, unit in (("0badc0de-2", "20"), ("0badc0de-1", "21"), ("0badc0de-9", "21")):
        session = _QueuedSession([(200, _CALLS)])
        api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
        with pytest.raises(C300XCallNotCurrentError) as raised:
            asyncio.run(api.async_hangup_doorbell_call(call_id, unit=unit))
        assert raised.value.current_call_id == "0badc0de-2"
        assert len(session.requests) == 1, (call_id, unit)

    session = _QueuedSession([(200, _CALLS), (200, '{"ok": true}')])
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    assert asyncio.run(api.async_answer_doorbell_call("0badc0de-2", unit="21")) == {"ok": True}
    assert session.requests[-1]["args"] == (
        "POST", "http://agent.local:8080/api/v1/calls/0badc0de-2/actions/answer",
    )
    # Without a unit the agent alone checks the call id: one request.
    session = _QueuedSession([(200, '{"ok": true}')])
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    assert asyncio.run(api.async_hangup_doorbell_call("0badc0de-1")) == {"ok": True}
    assert len(session.requests) == 1


_PENDING_RING = (
    '{"ok": true, "boot_id": "0badc0de", "current_call_id": "0badc0de-2", "calls": ['
    '{"call_id": "0badc0de-2", "kind": "ring", "state": "ringing", "unit": null,'
    ' "attribution": "pending", "answered_by": null, "end_reason": null, "can_hangup": true}]}'
)


@pytest.mark.parametrize("call_id", [None, "0badc0de-2"])
def test_a_unit_target_waits_while_the_ringing_unit_is_pending(
    monkeypatch: pytest.MonkeyPatch, call_id: str | None,
) -> None:
    # As unlock and video: right after the ring the current call has no unit
    # yet; answer and hangup with a unit target ask again, then decide.
    monkeypatch.setattr(_api_media, "_UNIT_PENDING_POLL_SECONDS", 0)
    session = _QueuedSession([(200, _PENDING_RING), (200, _PENDING_RING), (200, _CALLS),
                              (200, '{"ok": true, "answer_requested": true}')])
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    assert asyncio.run(api.async_answer_doorbell_call(call_id, unit="21"))["ok"] is True
    assert [request["args"] for request in session.requests] == [
        ("GET", "http://agent.local:8080/api/v1/calls")] * 3 + [
        ("POST", "http://agent.local:8080/api/v1/calls/0badc0de-2/actions/answer")]

    # The ring turns out to be another unit's: refused, nothing sent.
    session = _QueuedSession([(200, _PENDING_RING), (200, _CALLS)])
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    with pytest.raises(C300XCallNotCurrentError) as raised:
        asyncio.run(api.async_hangup_doorbell_call(call_id, unit="20"))
    assert raised.value.current_call_id == "0badc0de-2"
    assert len(session.requests) == 2


def test_a_unit_target_gives_up_when_the_ringing_unit_stays_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = iter([0.0, 0.5, 1.0, 1.29, 1.3])
    monkeypatch.setattr(_api_media, "_UNIT_PENDING_POLL_SECONDS", 0)
    monkeypatch.setattr(_api_media, "time", type("Clock", (), {"monotonic": staticmethod(lambda: next(clock))}))
    session = _QueuedSession([(200, _PENDING_RING)] * 5)
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]

    with pytest.raises(C300XCallUnitPendingError):
        asyncio.run(api.async_hangup_doorbell_call(unit="21"))
    # Until 0.3 s after the agent's latest stand-in (1 s); no action was sent.
    assert [request["args"][0] for request in session.requests] == ["GET"] * 5


def test_a_unit_answers_only_its_own_current_call() -> None:
    # A unit target without call_id: the current call must be that unit's.
    session = _QueuedSession([(200, _CALLS), (200, '{"ok": true, "answer_requested": true}')])
    api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    assert asyncio.run(api.async_answer_doorbell_call(unit="21")) == {"ok": True, "answer_requested": True}
    assert session.requests[-1]["args"] == (
        "POST", "http://agent.local:8080/api/v1/calls/0badc0de-2/actions/answer",
    )

    for unit in ("20", "22"):
        session = _QueuedSession([(200, _CALLS)])
        api = C300XAgentApi(session, "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
        with pytest.raises(C300XCallNotCurrentError) as raised:
            asyncio.run(api.async_hangup_doorbell_call(unit=unit))
        assert raised.value.current_call_id == "0badc0de-2"
        assert len(session.requests) == 1


@pytest.mark.parametrize("refusal", ["foreign_active_route", "unsupported_active_route"])
def test_a_foreign_active_route_is_named_instead_of_a_generic_setup_failure(refusal: str) -> None:
    from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError

    # The body http_device_user.c sends when the agent refuses route.conf.
    body = '{"ok":false,"error":"device_user_update_failed","detail":"' + refusal + '"}\n'
    api = C300XAgentApi(object(), "http://agent.local:8080", "agent-token")  # type: ignore[arg-type]
    with pytest.raises(C300XAgentApiConnectionError) as raised:
        api._raise_for_agent_status(500, body, "/api/v1/maintenance/device-user/actions/ensure-homeassistant")
    assert type(raised.value).__name__ == "C300XUnsupportedActiveRouteError"
    assert raised.value.agent_state == refusal
    assert raised.value.refusal == refusal  # type: ignore[attr-defined]


def test_http_error_text_names_the_agent_detail() -> None:
    """The reason the agent gives beside its error code reaches the log and the Repair."""

    from custom_components.bticino_c300x._api_normalize import _http_error_text

    body = '{"ok":false,"error":"device_user_update_failed","detail":"smartphone_route_reload_failed"}'
    assert _http_error_text(500, body) == (
        "device agent returned HTTP 500: device_user_update_failed (smartphone_route_reload_failed)"
    )
    assert _http_error_text(500, '{"error":"device_user_update_failed","detail":""}') == (
        "device agent returned HTTP 500: device_user_update_failed"
    )
    assert _http_error_text(409, '{"error":"maintenance_busy","detail":7}') == (
        "device agent returned HTTP 409: maintenance_busy"
    )
