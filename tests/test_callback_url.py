from __future__ import annotations

# ruff: noqa: E402,I001

import asyncio
import socket
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import pytest

from homeassistant.components import webhook

from custom_components.bticino_c300x import callback_url as callback_url_module
from custom_components.bticino_c300x.callback_url import (
    _preferred_source_ip,
    _route_candidates,
    _select_non_link_local_source_ip,
    _source_ip_is_usable,
    _replace_url_host,
    apply_callback_base_path,
    async_generate_agent_callback_url,
    async_rewrite_link_local_callback_url,
    NoLocalCallbackAddressError,
    async_suggest_callback_base_url,
    normalize_callback_base_url,
)
from custom_components.bticino_c300x.const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_CALLBACK_BASE_URL,
    DEFAULT_AGENT_PORT,
)

TEST_NET_IPV4 = "203.0.113.20"
TEST_NET_IPV6 = "2001:db8::10"


@pytest.fixture(autouse=True)
def callback_url_ha_boundary(monkeypatch):
    monkeypatch.setattr(webhook, "async_generate_url", lambda _hass, key, **_: f"http://homeassistant.local:8123/api/webhook/{key}")
    monkeypatch.setattr(webhook, "async_generate_path", lambda key: f"/api/webhook/{key}")


@dataclass
class _FakeEntry:
    data: dict[str, Any] = field(
        default_factory=lambda: {"agent_host": "c300x.local", "agent_port": 8091}
    )
    options: dict[str, Any] = field(default_factory=dict)


class _FakeHass:
    async def async_add_executor_job(self, func: Any, *args: Any) -> Any:
        return func(*args)


def test_preferred_source_ip_uses_ipv4_before_ipv6() -> None:
    assert _preferred_source_ip([TEST_NET_IPV6, TEST_NET_IPV4]) == TEST_NET_IPV4
    assert _preferred_source_ip([]) is None
    assert _preferred_source_ip(["not-an-ip", TEST_NET_IPV6]) == TEST_NET_IPV6


def test_source_ip_is_usable_rejects_non_routable_values() -> None:
    assert _source_ip_is_usable(TEST_NET_IPV4)
    assert _source_ip_is_usable(TEST_NET_IPV6)
    assert not _source_ip_is_usable("not-an-ip")
    assert not _source_ip_is_usable("127.0.0.1")
    assert not _source_ip_is_usable("0.0.0.0")
    assert not _source_ip_is_usable("fe80::1")


def test_replace_url_host_brackets_ipv6() -> None:
    assert _replace_url_host(
        callback_url_module.urlsplit("http://homeassistant.local:8123/api/webhook/x"),
        TEST_NET_IPV6,
    ) == f"http://[{TEST_NET_IPV6}]:8123/api/webhook/x"
    assert _replace_url_host(
        callback_url_module.urlsplit("http://homeassistant.local/api/webhook/x"),
        "ha.local",
    ) == "http://ha.local/api/webhook/x"


def test_normalize_callback_base_url_accepts_plain_http_endpoint() -> None:
    assert (
        normalize_callback_base_url(" http://192.0.2.10:8123/ ")
        == "http://192.0.2.10:8123"
    )


def test_normalize_callback_base_url_accepts_missing_port() -> None:
    assert normalize_callback_base_url("http://192.0.2.10") == "http://192.0.2.10"


@pytest.mark.parametrize(
    "value",
    [
        "ftp://192.0.2.10:8123",
        "http://homeassistant.local:8123",
        "http://127.0.0.1:8123",
        "http://0.0.0.0:8123",
        "http://[::]:8123",
        "http://[fe80::1]:8123",
        "http://192.0.2.10:8123/api",
        "http://user:pass@192.0.2.10:8123",
        "http://192.0.2.10:",
        "http://192.0.2.10:bad",
        "http://192.0.2.10:99999",
        "http://192.0.2.10:0",
        "http://[2001:db8::10]:bad",
    ],
)
def test_normalize_callback_base_url_rejects_unusable_targets(value: str) -> None:
    with pytest.raises(ValueError):
        normalize_callback_base_url(value)


def test_https_callback_preserves_scheme_name_and_port() -> None:
    assert normalize_callback_base_url(" HTTPS://ha.example.org:8123/ ") == (
        "https://ha.example.org:8123"
    )
    assert apply_callback_base_path(
        "/api/webhook/event-hook", "https://ha.example.org:8123"
    ) == "https://ha.example.org:8123/api/webhook/event-hook"


def test_https_callback_never_rewrites_certificate_hostname(monkeypatch) -> None:
    monkeypatch.setattr(
        callback_url_module, "_select_non_link_local_source_ip",
        lambda *_args: pytest.fail("HTTPS certificate identity must be preserved"),
    )
    url = "https://homeassistant.local:8123/api/webhook/event-hook"
    assert asyncio.run(async_rewrite_link_local_callback_url(
        _FakeHass(), _FakeEntry(), url,
    )) == url


def test_apply_callback_base_path_preserves_generated_webhook_path() -> None:
    assert (
        apply_callback_base_path(
            "/api/webhook/display-hook?x=1",
            "http://192.0.2.10:8123",
        )
        == "http://192.0.2.10:8123/api/webhook/display-hook?x=1"
    )


def test_agent_callback_url_rewrites_homeassistant_local_to_route_source() -> None:
    original_selector = callback_url_module._select_non_link_local_source_ip
    callback_url_module._select_non_link_local_source_ip = lambda *_args: TEST_NET_IPV4
    try:
        result = asyncio.run(
            async_generate_agent_callback_url(
                _FakeHass(),  # type: ignore[arg-type]
                _FakeEntry(),  # type: ignore[arg-type]
                "display-hook",
            )
        )
    finally:
        callback_url_module._select_non_link_local_source_ip = original_selector

    parsed = callback_url_module.urlsplit(result)
    assert parsed.hostname == TEST_NET_IPV4
    assert parsed.port == 8123
    assert parsed.path.endswith("/display-hook")


def test_agent_callback_url_uses_configured_base_before_route_rewrite() -> None:
    original_selector = callback_url_module._select_non_link_local_source_ip
    callback_url_module._select_non_link_local_source_ip = lambda *_args: pytest.fail(
        "configured callback base URL must not need route source probing"
    )
    try:
        result = asyncio.run(
            async_generate_agent_callback_url(
                _FakeHass(),  # type: ignore[arg-type]
                _FakeEntry(
                    options={CONF_CALLBACK_BASE_URL: "http://192.0.2.10:8123"}
                ),  # type: ignore[arg-type]
                "event-hook",
            )
        )
    finally:
        callback_url_module._select_non_link_local_source_ip = original_selector

    parsed = callback_url_module.urlsplit(result)
    assert parsed.hostname == "192.0.2.10"
    assert parsed.path.endswith("/event-hook")


def test_agent_callback_url_uses_configured_base_when_ha_url_is_unavailable(
    monkeypatch,
) -> None:

    def fail_generate_url(*_args: Any, **_kwargs: Any) -> str:
        from homeassistant.helpers.network import NoURLAvailableError as CurrentError

        raise CurrentError

    monkeypatch.setattr(webhook, "async_generate_url", fail_generate_url)
    monkeypatch.setattr(
        callback_url_module,
        "_select_non_link_local_source_ip",
        lambda *_args: pytest.fail(
            "configured callback base URL must not need source probing"
        ),
    )

    result = asyncio.run(
        async_generate_agent_callback_url(
            _FakeHass(),  # type: ignore[arg-type]
            _FakeEntry(options={CONF_CALLBACK_BASE_URL: "http://192.0.2.10:8123"}),
            "event-hook",
        )
    )

    assert result == "http://192.0.2.10:8123/api/webhook/event-hook"


def test_agent_callback_url_falls_back_to_route_source_when_ha_url_is_unavailable(
    monkeypatch,
) -> None:

    def fail_generate_url(*_args: Any, **_kwargs: Any) -> str:
        from homeassistant.helpers.network import NoURLAvailableError as CurrentError

        raise CurrentError

    monkeypatch.setattr(webhook, "async_generate_url", fail_generate_url)
    monkeypatch.setattr(
        callback_url_module,
        "_select_non_link_local_source_ip",
        lambda *_args: TEST_NET_IPV4,
    )

    result = asyncio.run(
        async_generate_agent_callback_url(
            _FakeHass(),  # type: ignore[arg-type]
            _FakeEntry(),
            "event-hook",
        )
    )

    assert result == f"http://{TEST_NET_IPV4}:8123/api/webhook/event-hook"


def test_suggest_callback_base_url_uses_configured_value_without_probe() -> None:
    result = asyncio.run(
        async_suggest_callback_base_url(
            _FakeHass(),  # type: ignore[arg-type]
            _FakeEntry(options={CONF_CALLBACK_BASE_URL: "http://192.0.2.10:8123"}),
        )
    )

    assert result == "http://192.0.2.10:8123"


def test_suggest_callback_base_url_probes_agent_route(monkeypatch) -> None:
    probed: list[tuple[str, int]] = []

    def route_source(host: str, port: int) -> str:
        probed.append((host, port))
        return TEST_NET_IPV4

    monkeypatch.setattr(
        callback_url_module,
        "_select_non_link_local_source_ip",
        route_source,
    )

    result = asyncio.run(
        async_suggest_callback_base_url(
            _FakeHass(),  # type: ignore[arg-type]
            _FakeEntry(data={CONF_AGENT_HOST: TEST_NET_IPV4, CONF_AGENT_PORT: "bad"}),
        )
    )

    assert result == f"http://{TEST_NET_IPV4}:8123"
    assert probed == [(TEST_NET_IPV4, DEFAULT_AGENT_PORT)]


def test_suggest_callback_base_url_returns_empty_for_invalid_config_or_no_route(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        callback_url_module,
        "_select_non_link_local_source_ip",
        lambda *_args: None,
    )

    assert (
        asyncio.run(
            async_suggest_callback_base_url(
                _FakeHass(),  # type: ignore[arg-type]
                _FakeEntry(data={CONF_AGENT_HOST: ""}),
            )
        )
        == ""
    )
    assert (
        asyncio.run(
            async_suggest_callback_base_url(
                _FakeHass(),  # type: ignore[arg-type]
                _FakeEntry(
                    data={CONF_AGENT_HOST: TEST_NET_IPV4},
                    options={CONF_CALLBACK_BASE_URL: "bad"},
                ),
            )
        )
        == ""
    )


def test_rewrite_link_local_callback_url_uses_route_source(monkeypatch) -> None:
    monkeypatch.setattr(
        callback_url_module,
        "_select_non_link_local_source_ip",
        lambda _host, _port: TEST_NET_IPV4,
    )

    result = asyncio.run(
        async_rewrite_link_local_callback_url(
            _FakeHass(),  # type: ignore[arg-type]
            _FakeEntry(),
            "http://homeassistant.local:8123/api/webhook/x",
        )
    )

    assert result == f"http://{TEST_NET_IPV4}:8123/api/webhook/x"


def test_rewrite_link_local_callback_url_keeps_non_rewritable_or_unroutable(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        callback_url_module,
        "_select_non_link_local_source_ip",
        lambda *_args: None,
    )

    assert (
        asyncio.run(
            async_rewrite_link_local_callback_url(
                _FakeHass(),  # type: ignore[arg-type]
                _FakeEntry(),
                "http://192.0.2.10:8123/api/webhook/x",
            )
        )
        == "http://192.0.2.10:8123/api/webhook/x"
    )
    assert (
        asyncio.run(
            async_rewrite_link_local_callback_url(
                _FakeHass(),  # type: ignore[arg-type]
                _FakeEntry(data={CONF_AGENT_HOST: ""}),
                "http://homeassistant.local:8123/api/webhook/x",
            )
        )
        == "http://homeassistant.local:8123/api/webhook/x"
    )
    assert (
        asyncio.run(
            async_rewrite_link_local_callback_url(
                _FakeHass(),  # type: ignore[arg-type]
                _FakeEntry(data={CONF_AGENT_HOST: "c300x.local", CONF_AGENT_PORT: "bad"}),
                "http://homeassistant.local:8123/api/webhook/x",
            )
        )
        == "http://homeassistant.local:8123/api/webhook/x"
    )


def test_route_candidates_normalizes_ipv6_zone_and_handles_resolution_errors(
    monkeypatch,
) -> None:
    calls: list[tuple[str, int]] = []

    def fake_getaddrinfo(host, port, **_kwargs):  # noqa: ANN001
        calls.append((host, port))
        return [(1, 2, 3, "", ("target", port))]

    monkeypatch.setattr(callback_url_module.socket, "getaddrinfo", fake_getaddrinfo)

    assert _route_candidates("[fe80::1%25eth0]", 8091) == [
        (1, 2, 3, "", ("target", 8091))
    ]
    assert calls == [("fe80::1%eth0", 8091)]

    monkeypatch.setattr(
        callback_url_module.socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("dns")),
    )
    assert _route_candidates("bad", 8091) == []


def test_select_non_link_local_source_ip_uses_socket_route(monkeypatch) -> None:
    monkeypatch.setattr(
        callback_url_module,
        "_route_candidates",
        lambda _host, _port: [
            (1, 2, 3, "", ("target", 8091)),
            (1, 2, 3, "", ("target2", 8091)),
        ],
    )
    sockets = [
        _FakeRouteSocket(OSError("connect")),
        _FakeRouteSocket(None, ("192.0.2.44", 55000)),
    ]
    monkeypatch.setattr(
        callback_url_module.socket,
        "socket",
        lambda *_args: sockets.pop(0),
    )

    assert _select_non_link_local_source_ip("c300x.local", 8091) == "192.0.2.44"


def test_select_non_link_local_source_ip_rejects_unusable_route_sources(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        callback_url_module,
        "_route_candidates",
        lambda _host, _port: [(1, 2, 3, "", ("target", 8091))],
    )
    monkeypatch.setattr(
        callback_url_module.socket,
        "socket",
        lambda *_args: _FakeRouteSocket(None, ("127.0.0.1", 55000)),
    )

    assert _select_non_link_local_source_ip("c300x.local", 8091) is None


class _FakeRouteSocket:
    def __init__(
        self,
        connect_error: OSError | None,
        source: tuple[str, int] = ("127.0.0.1", 0),
    ) -> None:
        self._connect_error = connect_error
        self._source = source

    def __enter__(self) -> _FakeRouteSocket:
        return self

    def __exit__(self, *_args) -> None:  # noqa: ANN002
        return None

    def settimeout(self, _timeout: float) -> None:
        return None

    def connect(self, _sockaddr: tuple) -> None:
        if self._connect_error is not None:
            raise self._connect_error

    def getsockname(self) -> tuple[str, int]:
        return self._source


@pytest.mark.parametrize(
    "url",
    [
        "http://homeassistant.local.:8123",  # trailing dot, still mDNS
        "http://127.1:8123",  # short spelling of loopback
        "http://2130706433",  # 127.0.0.1 as one number
        "http://a b:8123",  # not a host name
    ],
)
def test_normalize_callback_base_url_rejects_disguised_or_malformed_hosts(url: str) -> None:
    with pytest.raises(ValueError):
        normalize_callback_base_url(url)


def test_normalize_callback_base_url_keeps_ordinary_names_and_addresses() -> None:
    assert normalize_callback_base_url("http://ha.example.org.:8123") == (
        "http://ha.example.org.:8123"
    )
    assert normalize_callback_base_url("http://ha_core:8123") == "http://ha_core:8123"
    assert normalize_callback_base_url("http://192.0.2.10:8123") == "http://192.0.2.10:8123"


def _getaddrinfo_v4_and_v6(_host, port, **_kwargs):
    return [
        (socket.AF_INET6, socket.SOCK_DGRAM, 17, "", ("2001:db8::10", port, 0, 0)),
        (socket.AF_INET, socket.SOCK_DGRAM, 17, "", ("192.0.2.10", port)),
    ]


class _NoIpv6Socket:
    """A host without IPv6 support refuses to create an AF_INET6 socket."""

    def __init__(self, family, *_args):
        if family == socket.AF_INET6:
            raise OSError(97, "Address family not supported by protocol")

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def settimeout(self, _timeout):
        pass

    def connect(self, _sockaddr):
        pass

    def getsockname(self):
        return ("192.0.2.2", 5555)


def test_source_ip_selection_skips_an_address_family_the_host_lacks(monkeypatch) -> None:
    monkeypatch.setattr(callback_url_module.socket, "getaddrinfo", _getaddrinfo_v4_and_v6)
    monkeypatch.setattr(callback_url_module.socket, "socket", _NoIpv6Socket)

    assert _select_non_link_local_source_ip("c300x.example", 8080) == "192.0.2.2"


class _ConfiguredHass(_FakeHass):
    def __init__(self, *, external_url=None, use_ssl=False, port=8123) -> None:
        self.config = SimpleNamespace(
            external_url=external_url,
            api=SimpleNamespace(use_ssl=use_ssl, port=port),
        )


def _internal_url(monkeypatch, base_url: str) -> list[dict[str, Any]]:
    calls: list[dict[str, Any]] = []

    def generate(_hass: Any, key: str, **kwargs: Any) -> str:
        calls.append(kwargs)
        return f"{base_url}/api/webhook/{key}"

    monkeypatch.setattr(webhook, "async_generate_url", generate)
    monkeypatch.setattr(
        callback_url_module, "_select_non_link_local_source_ip", lambda *_args: TEST_NET_IPV4
    )
    return calls


def test_derived_https_internal_url_is_used_as_is_and_asks_only_for_internal(
    monkeypatch,
) -> None:
    calls = _internal_url(monkeypatch, "https://ha.lan.example:8123")

    result = asyncio.run(
        async_generate_agent_callback_url(
            _ConfiguredHass(external_url="https://abc.ui.nabu.casa", use_ssl=True),
            _FakeEntry(),
            "event-hook",
        )
    )

    assert result == "https://ha.lan.example:8123/api/webhook/event-hook"
    assert calls == [
        {
            "allow_internal": True,
            "allow_external": False,
            "allow_ip": True,
            "prefer_external": False,
        }
    ]


@pytest.mark.parametrize(
    ("internal", "external"),
    [
        ("https://myhome.duckdns.example:8123", "https://myhome.duckdns.example:8123"),
        ("https://MyHome.duckdns.example.", "https://myhome.duckdns.example"),
        ("https://abc123.ui.nabu.casa", None),
    ],
)
def test_internal_url_naming_the_external_or_cloud_host_is_never_used(
    monkeypatch, internal, external
) -> None:
    _internal_url(monkeypatch, internal)

    result = asyncio.run(
        async_generate_agent_callback_url(
            _ConfiguredHass(external_url=external, port=8124),
            _FakeEntry(),
            "event-hook",
        )
    )

    assert result == f"http://{TEST_NET_IPV4}:8124/api/webhook/event-hook"
    with pytest.raises(NoLocalCallbackAddressError):
        asyncio.run(
            async_generate_agent_callback_url(
                _ConfiguredHass(external_url=external, use_ssl=True),
                _FakeEntry(),
                "event-hook",
            )
        )


@pytest.mark.parametrize(
    "internal",
    [None, "https://192.0.2.10:8123", "https://[2001:db8::10]:8123"],
)
def test_https_only_home_assistant_never_gets_an_https_address_by_ip(
    monkeypatch, internal
) -> None:
    if internal is None:
        from homeassistant.helpers.network import NoURLAvailableError

        def generate(*_args: Any, **_kwargs: Any) -> str:
            raise NoURLAvailableError

        monkeypatch.setattr(webhook, "async_generate_url", generate)
        monkeypatch.setattr(
            callback_url_module,
            "_select_non_link_local_source_ip",
            lambda *_args: pytest.fail("an https address by IP must not be probed"),
        )
    else:
        _internal_url(monkeypatch, internal)

    with pytest.raises(NoLocalCallbackAddressError):
        asyncio.run(
            async_generate_agent_callback_url(
                _ConfiguredHass(use_ssl=True, port=8443), _FakeEntry(), "event-hook"
            )
        )


def test_https_only_home_assistant_keeps_a_manual_address_as_entered(monkeypatch) -> None:
    _internal_url(monkeypatch, "https://192.0.2.10:8123")
    entry = _FakeEntry(options={CONF_CALLBACK_BASE_URL: "https://192.0.2.10:8443"})

    result = asyncio.run(
        async_generate_agent_callback_url(_ConfiguredHass(use_ssl=True), entry, "event-hook")
    )

    assert result == "https://192.0.2.10:8443/api/webhook/event-hook"


def test_url_generation_errors_never_retry_with_external_defaults(monkeypatch) -> None:
    calls: list[dict[str, Any]] = []

    def generate(_hass: Any, key: str, **kwargs: Any) -> str:
        calls.append(kwargs)
        if kwargs.get("allow_external") is not False:
            return f"https://abc123.ui.nabu.casa/api/webhook/{key}"
        raise TypeError("unexpected keyword")

    monkeypatch.setattr(webhook, "async_generate_url", generate)

    with pytest.raises(TypeError):
        asyncio.run(
            async_generate_agent_callback_url(_ConfiguredHass(), _FakeEntry(), "event-hook")
        )
    assert all(call.get("allow_external") is False for call in calls)


@pytest.mark.parametrize(
    ("use_ssl", "port", "expected"),
    [
        (True, 8443, ""),
        (False, 8124, f"http://{TEST_NET_IPV4}:8124"),
        (False, None, f"http://{TEST_NET_IPV4}:8123"),
    ],
)
def test_suggested_local_address_follows_home_assistant_tls(
    monkeypatch, use_ssl, port, expected
) -> None:
    monkeypatch.setattr(
        callback_url_module, "_select_non_link_local_source_ip", lambda *_args: TEST_NET_IPV4
    )

    result = asyncio.run(
        async_suggest_callback_base_url(
            _ConfiguredHass(use_ssl=use_ssl, port=port),
            _FakeEntry(data={CONF_AGENT_HOST: TEST_NET_IPV4}),
        )
    )

    assert result == expected


@pytest.mark.parametrize("internal", ["https://198.51.100.5:8123", "https://[2001:db8::10]"])
def test_https_internal_url_by_ip_never_switches_the_agent_to_tls(monkeypatch, internal) -> None:
    _internal_url(monkeypatch, internal)

    result = asyncio.run(
        async_generate_agent_callback_url(_ConfiguredHass(port=8124), _FakeEntry(), "event-hook")
    )

    assert result == f"http://{TEST_NET_IPV4}:8124/api/webhook/event-hook"
