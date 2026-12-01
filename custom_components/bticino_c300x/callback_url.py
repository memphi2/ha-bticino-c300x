"""Callback URL helpers for C300X agent registrations."""

from __future__ import annotations

import ipaddress
import socket
from typing import Any
from urllib.parse import SplitResult, urlsplit, urlunsplit

from homeassistant.core import HomeAssistant

from .api_errors import C300XAgentApiError
from .callback_target import (
    callback_host_needs_rewrite,
    callback_host_type,
    callback_target_is_supported,
    clean_callback_host,
)
from .const import (
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_CALLBACK_BASE_URL,
    DEFAULT_AGENT_PORT,
)
from .entry_config import entry_config_value
from .entry_types import BticinoC300XConfigEntry

_SOURCE_CONNECT_TIMEOUT_SECONDS = 0.35
_DEFAULT_CALLBACK_PORT = 8123
_NABU_CASA_DOMAIN = "nabu.casa"


class NoLocalCallbackAddressError(C300XAgentApiError):
    """HA answers only on https and no local host name for it is known."""

    def __init__(self) -> None:
        super().__init__(
            "Home Assistant answers only on https and no local address with a host name is known"
        )


async def async_generate_agent_callback_url(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    webhook_id: str,
) -> str:
    """Generate a HA webhook URL suitable for callbacks from the device agent.

    Home Assistant's default internal URL is often ``homeassistant.local``. On
    IPv6-enabled networks that can resolve to a link-local address, which is a
    poor callback target for the C300X and can also make the display bridge feel
    flaky. For agent callbacks we can safely replace only local/link-local hosts
    with HA's source address for the configured agent route.
    """

    from homeassistant.components import webhook
    from homeassistant.helpers.network import NoURLAvailableError

    callback_base_url = str(entry_config_value(entry, CONF_CALLBACK_BASE_URL, "") or "")
    callback_path = webhook.async_generate_path(webhook_id)
    if callback_base_url.strip():
        callback_url = apply_callback_base_path(callback_path, callback_base_url)
        return await async_rewrite_link_local_callback_url(hass, entry, callback_url)

    try:
        # Only the internal URL: the external one may be a cloud relay.
        callback_url = webhook.async_generate_url(
            hass,
            webhook_id,
            allow_internal=True,
            allow_external=False,
            allow_ip=True,
            prefer_external=False,
        )
        parts = urlsplit(callback_url)
        if _is_external_host(hass, parts.hostname):
            raise NoURLAvailableError
        # A certificate names a host: never switch the agent to TLS for an IP.
        if parts.scheme.lower() == "https" and _is_ip_literal(parts.hostname):
            raise NoURLAvailableError
    except NoURLAvailableError:
        if ha_serves_only_https(hass):
            raise NoLocalCallbackAddressError from None
        callback_base_url = await async_suggest_callback_base_url(hass, entry)
        if not callback_base_url:
            raise
        callback_url = apply_callback_base_path(callback_path, callback_base_url)
    return await async_rewrite_link_local_callback_url(hass, entry, callback_url)


def ha_serves_only_https(hass: HomeAssistant) -> bool:
    """Return whether HA's own HTTP server serves TLS, so it has no http port."""

    api = getattr(getattr(hass, "config", None), "api", None)
    return getattr(api, "use_ssl", False) is True


def _is_ip_literal(host: str | None) -> bool:
    try:
        ipaddress.ip_address(clean_callback_host(host))
    except ValueError:
        return False
    return True


def _is_external_host(hass: HomeAssistant, host: str | None) -> bool:
    """Return whether an internal URL names HA's external or cloud host."""

    clean_host = clean_callback_host(host)
    if not clean_host:
        return False
    if clean_host == _NABU_CASA_DOMAIN or clean_host.endswith(f".{_NABU_CASA_DOMAIN}"):
        return True
    external_url = getattr(getattr(hass, "config", None), "external_url", None)
    return bool(external_url) and clean_callback_host(urlsplit(str(external_url)).hostname) == clean_host


async def async_suggest_callback_base_url(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
) -> str:
    """Suggest a local HTTP callback base URL without mutating the entry.

    An HA that serves only https has no http address, and an https address by
    IP fails the certificate check, so nothing is suggested then.
    """

    try:
        configured = normalize_callback_base_url(
            entry_config_value(entry, CONF_CALLBACK_BASE_URL, "") or ""
        )
    except ValueError:
        configured = ""
    if configured:
        return configured
    if ha_serves_only_https(hass):
        return ""

    agent_host = str(entry_config_value(entry, CONF_AGENT_HOST, "") or "").strip()
    if not agent_host:
        return ""
    try:
        agent_port = int(entry_config_value(entry, CONF_AGENT_PORT, DEFAULT_AGENT_PORT))
    except (TypeError, ValueError):
        agent_port = DEFAULT_AGENT_PORT
    source_ip = await hass.async_add_executor_job(
        _select_non_link_local_source_ip,
        agent_host,
        agent_port,
    )
    if source_ip is None:
        return ""
    port = getattr(getattr(getattr(hass, "config", None), "api", None), "port", None)
    if not isinstance(port, int) or isinstance(port, bool) or not 0 < port < 65536:
        port = _DEFAULT_CALLBACK_PORT
    return urlunsplit(("http", f"{_format_url_host(source_ip)}:{port}", "", "", ""))


def _valid_callback_hostname(hostname: str) -> bool:
    """Return true for an IP literal or a name made of host name characters."""

    try:
        ipaddress.ip_address(hostname.split("%", 1)[0])
    except ValueError:
        return all(char.isascii() and (char.isalnum() or char in "-._") for char in hostname)
    return True


def normalize_callback_base_url(value: object) -> str:
    """Validate and normalize an HTTP(S) callback base URL.

    Empty values disable the override. HTTPS requires a compatible agent and
    a certificate valid for the configured host.
    """

    text = str(value or "").strip().rstrip("/")
    if not text:
        return ""
    parts = urlsplit(text)
    _valid_callback_port(parts)
    host_type = callback_host_type(parts.hostname)
    if (
        parts.scheme.lower() not in {"http", "https"}
        or not parts.hostname
        or not _valid_callback_hostname(parts.hostname)
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or parts.path not in {"", "/"}
        or callback_target_is_supported(
            parts.scheme, host_type, https_supported=True
        ) is not True
    ):
        raise ValueError("callback base URL must be a reachable HTTP or HTTPS URL")
    return urlunsplit((parts.scheme.lower(), parts.netloc, "", "", ""))


def validated_callback_base_url(
    user_input: dict[str, Any],
    errors: dict[str, str],
) -> str:
    """Validate a local HA callback base URL from flow input, recording errors."""

    try:
        return normalize_callback_base_url(user_input.get(CONF_CALLBACK_BASE_URL, ""))
    except ValueError:
        errors[CONF_CALLBACK_BASE_URL] = "invalid_callback_base_url"
        return ""


def apply_callback_base_path(callback_path: str, callback_base_url: str) -> str:
    """Return a callback URL using a generated webhook path and base endpoint."""

    base_url = normalize_callback_base_url(callback_base_url)
    callback = urlsplit(callback_path)
    base = urlsplit(base_url)
    return urlunsplit((base.scheme, base.netloc, callback.path, callback.query, ""))


async def async_rewrite_link_local_callback_url(
    hass: HomeAssistant,
    entry: BticinoC300XConfigEntry,
    callback_url: str,
) -> str:
    """Replace mDNS/link-local callback hosts with a routable HA source address."""

    parts = urlsplit(callback_url)
    # Replacing the hostname would change SNI and the certificate identity.
    if parts.scheme.lower() == "https":
        return callback_url
    if not callback_host_needs_rewrite(parts.hostname):
        return callback_url

    agent_host = str(entry_config_value(entry, CONF_AGENT_HOST, "") or "").strip()
    if not agent_host:
        return callback_url
    try:
        agent_port = int(entry_config_value(entry, CONF_AGENT_PORT, DEFAULT_AGENT_PORT))
    except (TypeError, ValueError):
        agent_port = DEFAULT_AGENT_PORT

    source_ip = await hass.async_add_executor_job(
        _select_non_link_local_source_ip,
        agent_host,
        agent_port,
    )
    if source_ip is None:
        return callback_url
    return _replace_url_host(parts, source_ip)


def _valid_callback_port(parts: SplitResult) -> int | None:
    """Return a valid explicit callback port or reject malformed ports."""

    try:
        port = parts.port
    except ValueError as err:
        raise ValueError("callback base URL port is invalid") from err
    if port == 0 or parts.netloc.endswith(":"):
        raise ValueError("callback base URL port is invalid")
    return port


def _select_non_link_local_source_ip(agent_host: str, agent_port: int) -> str | None:
    """Return HA's preferred non-link-local source IP for the agent route."""

    candidates: list[str] = []
    for family, socktype, proto, _canonname, sockaddr in _route_candidates(
        agent_host,
        agent_port,
    ):
        # Inside the try: a host without IPv6 cannot even create the socket.
        try:
            with socket.socket(family, socktype, proto) as sock:
                sock.settimeout(_SOURCE_CONNECT_TIMEOUT_SECONDS)
                sock.connect(sockaddr)
                source = str(sock.getsockname()[0])
        except OSError:
            continue
        source = source.split("%", 1)[0]
        if not _source_ip_is_usable(source):
            continue
        candidates.append(source)

    return _preferred_source_ip(candidates)


def _route_candidates(
    agent_host: str,
    agent_port: int,
) -> list[tuple[int, int, int, str, tuple[Any, ...]]]:
    host = agent_host.strip()
    if host.startswith("[") and "]" in host:
        host = host[1 : host.index("]")]
    host = host.replace("%25", "%")
    try:
        return list(socket.getaddrinfo(host, agent_port, type=socket.SOCK_DGRAM))
    except OSError:
        return []


def _source_ip_is_usable(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return not (address.is_link_local or address.is_loopback or address.is_unspecified)


def _preferred_source_ip(candidates: list[str]) -> str | None:
    if not candidates:
        return None
    unique = list(dict.fromkeys(candidates))
    for value in unique:
        try:
            if ipaddress.ip_address(value).version == 4:
                return value
        except ValueError:
            continue
    for value in unique:
        try:
            ipaddress.ip_address(value)
        except ValueError:
            continue
        return value
    return None


def _replace_url_host(parts: SplitResult, host: str) -> str:
    hostname = _format_url_host(host)
    netloc = hostname
    if parts.port is not None:
        netloc = f"{netloc}:{parts.port}"
    return urlunsplit(
        (parts.scheme, netloc, parts.path, parts.query, parts.fragment)
    )


def _format_url_host(host: str) -> str:
    try:
        if ipaddress.ip_address(host).version == 6:
            return f"[{host}]"
    except ValueError:
        pass
    return host
