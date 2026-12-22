"""Exercise agent TLS following the callback URL without HTTP work or restart loops."""

import asyncio
from unittest.mock import AsyncMock

import pytest

from custom_components.bticino_c300x._api_normalize import normalize_auth_config_status
from custom_components.bticino_c300x.api import (
    C300XAgentApiError,
    C300XAgentApiUnsupportedError,
)
from custom_components.bticino_c300x.api_errors import C300XStationBusyError
from custom_components.bticino_c300x.callback_transport import CallbackTransport


def _capabilities(*, active=False, configured=None, available=None):
    return {
        "https_callbacks_configurable": True,
        "https_callbacks_enabled": active,
        "https_callbacks_configured": active if configured is None else configured,
        "https_callbacks": active if available is None else available,
    }


def _transport(capabilities=None):
    api = AsyncMock()
    return CallbackTransport(api, capabilities or {}), api


@pytest.mark.parametrize("capabilities", [{}, _capabilities()])
def test_http_never_calls_transport_api(capabilities):
    transport, api = _transport(capabilities)
    for _ in range(3):
        assert not asyncio.run(transport.async_prepare("http://192.0.2.1/callback"))
    assert not api.mock_calls


def test_derived_https_url_enables_agent_tls_without_an_override():
    transport, api = _transport(_capabilities())
    api.async_configure_callback_https.return_value = normalize_auth_config_status(
        {"https_callbacks_configured": True}
    )
    api.async_validate_setup.return_value = {
        "capabilities": _capabilities(configured=True)
    }
    with pytest.raises(C300XAgentApiError, match="awaiting agent restart"):
        asyncio.run(transport.async_prepare("https://ha.example.com/callback"))
    api.async_configure_callback_https.assert_awaited_once_with(True)
    api.async_restart_agent.assert_awaited_once_with(only_if_idle=True)
    api.async_validate_setup.return_value = {"capabilities": _capabilities(active=True)}
    assert asyncio.run(transport.async_prepare("https://ha.example.com/callback"))
    api.reset_mock()
    assert not asyncio.run(transport.async_prepare("https://ha.example.com/callback"))
    assert not api.mock_calls


def test_changed_callback_scheme_reconciles_again_with_one_new_restart():
    transport, api = _transport(_capabilities(active=True))
    assert not asyncio.run(transport.async_prepare("https://ha.example.com/callback"))
    assert not api.mock_calls
    api.async_configure_callback_https.return_value = normalize_auth_config_status(
        {"https_callbacks_configured": False}
    )
    api.async_validate_setup.return_value = {
        "capabilities": _capabilities(active=True, configured=False)
    }
    for _ in range(2):
        with pytest.raises(C300XAgentApiError, match="awaiting agent restart"):
            asyncio.run(transport.async_prepare("http://192.0.2.1:8123/callback"))
    api.async_configure_callback_https.assert_awaited_once_with(False)
    api.async_restart_agent.assert_awaited_once_with(only_if_idle=True)
    api.async_validate_setup.return_value = {"capabilities": _capabilities()}
    assert asyncio.run(transport.async_prepare("http://192.0.2.1:8123/callback"))


def test_https_requires_an_opt_in_capable_agent():
    transport, api = _transport()
    with pytest.raises(C300XAgentApiUnsupportedError, match="Update"):
        asyncio.run(transport.async_prepare("https://ha.example.com/callback"))
    assert not api.mock_calls


@pytest.mark.parametrize("enable", [False, True])
def test_mode_change_writes_and_restarts_once_then_stays_idle(enable):
    url = f"{'https' if enable else 'http'}://ha.example.com"
    transport, api = _transport(_capabilities(active=not enable))
    api.async_configure_callback_https.return_value = normalize_auth_config_status({
        "https_callbacks_configured": enable
    })
    api.async_validate_setup.return_value = {
        "capabilities": _capabilities(active=not enable, configured=enable)
    }
    for _ in range(2):
        with pytest.raises(C300XAgentApiError, match="awaiting agent restart"):
            asyncio.run(transport.async_prepare(url))
    api.async_configure_callback_https.assert_awaited_once_with(enable)
    api.async_restart_agent.assert_awaited_once_with(only_if_idle=True)
    api.async_validate_setup.return_value = {"capabilities": _capabilities(active=enable)}
    assert asyncio.run(transport.async_prepare(url))
    api.reset_mock()
    assert not asyncio.run(transport.async_prepare(url))
    assert not api.mock_calls


def test_busy_station_defers_restart_without_rewriting_config():
    transport, api = _transport(_capabilities())
    api.async_configure_callback_https.return_value = {"https_callbacks_configured": True}
    api.async_restart_agent.side_effect = [C300XStationBusyError("409 station_busy"), {}]
    api.async_validate_setup.return_value = {
        "capabilities": _capabilities(configured=True)
    }
    with pytest.raises(C300XStationBusyError, match="station_busy"):
        asyncio.run(transport.async_prepare("https://ha.example.com"))
    with pytest.raises(C300XAgentApiError, match="awaiting agent restart"):
        asyncio.run(transport.async_prepare("https://ha.example.com"))
    api.async_configure_callback_https.assert_awaited_once_with(True)
    assert api.async_restart_agent.await_count == 2


def test_pending_opt_in_can_be_cancelled_without_restart():
    transport, api = _transport(_capabilities(configured=True))
    api.async_configure_callback_https.return_value = {"https_callbacks_configured": False}
    assert asyncio.run(transport.async_prepare("http://192.0.2.1/callback"))
    api.async_configure_callback_https.assert_awaited_once_with(False)
    api.async_restart_agent.assert_not_awaited()


def test_enabled_but_unavailable_tls_never_restarts_or_falls_back():
    transport, api = _transport(_capabilities(active=True, available=False))
    for _ in range(2):
        with pytest.raises(C300XAgentApiError, match="unavailable"):
            asyncio.run(transport.async_prepare("https://ha.example.com"))
    assert not api.mock_calls


def test_config_requires_confirmation_before_restart():
    transport, api = _transport(_capabilities())
    api.async_configure_callback_https.return_value = {}
    with pytest.raises(C300XAgentApiError, match="did not confirm"):
        asyncio.run(transport.async_prepare("https://ha.example.com"))
    api.async_restart_agent.assert_not_awaited()


def test_already_enabled_https_needs_no_requests():
    transport, api = _transport(_capabilities(active=True))
    assert not asyncio.run(transport.async_prepare("https://ha.example.com"))
    assert not api.mock_calls


def test_overlapping_registration_attempts_do_not_duplicate_mode_changes():
    async def scenario():
        transport, api = _transport(_capabilities())

        async def configure(enabled):
            await asyncio.sleep(0)
            return normalize_auth_config_status({"https_callbacks_configured": enabled})

        api.async_configure_callback_https.side_effect = configure
        api.async_validate_setup.return_value = {
            "capabilities": _capabilities(configured=True)
        }
        results = await asyncio.gather(
            transport.async_prepare("https://ha.example.com"),
            transport.async_prepare("https://ha.example.com"),
            return_exceptions=True,
        )
        assert all(isinstance(result, C300XAgentApiError) for result in results)
        api.async_configure_callback_https.assert_awaited_once_with(True)
        api.async_restart_agent.assert_awaited_once_with(only_if_idle=True)

    asyncio.run(scenario())
