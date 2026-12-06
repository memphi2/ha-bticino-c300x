"""First-test bootstrap must not migrate Companion or assume an unknown model."""

import asyncio

import pytest
from test_config_flow_bootstrap_retry import _bootstrap_flow

from custom_components.bticino_c300x import config_flow
from custom_components.bticino_c300x.api_errors import C300XAgentApiError


@pytest.mark.parametrize("model", ["C100X", "C300X", ""])
def test_postinstall_identity_controls_legacy_migration(monkeypatch, model):
    flow = _bootstrap_flow(monkeypatch, model=model)
    # Model is learned after bootstrap, not guessed from the login default.
    assert not flow._setup_agent_info

    result = asyncio.run(flow.async_step_agent_missing({"bootstrap_install_agent": True}))
    assert result["step_id"] == "user_features"
    config_flow._async_agent_ready_for_setup.assert_awaited_once()
    migrate = config_flow.async_migrate_legacy_mqtt_for_connection
    if model == "C300X":
        migrate.assert_awaited_once()
    else:
        migrate.assert_not_awaited()


def test_failed_postinstall_identity_never_migrates(monkeypatch):
    flow = _bootstrap_flow(monkeypatch)
    config_flow._async_agent_ready_for_setup.side_effect = C300XAgentApiError("identity unavailable")
    result = asyncio.run(flow.async_step_agent_missing({"bootstrap_install_agent": True}))
    assert result["step_id"] == "bootstrap_verify" and result["errors"] == {"base": "device_install_verify_failed"}
    config_flow.async_migrate_legacy_mqtt_for_connection.assert_not_awaited()
