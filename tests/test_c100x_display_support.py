"""Unsupported display settings stay inert, including across offline restarts."""

import asyncio
from dataclasses import replace
from types import MappingProxyType, SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import ServiceValidationError
from test_config_flow_bootstrap_retry import _STATION, _bootstrap_flow, _installed

from custom_components.bticino_c300x import config_flow, notify, runtime_manager
from custom_components.bticino_c300x.api_errors import C300XAgentApiConnectionError
from custom_components.bticino_c300x.capabilities import (
    entry_device_ui_configured,
    entry_device_ui_enabled,
)
from custom_components.bticino_c300x.config_flow_display_menu import display_menu
from custom_components.bticino_c300x.config_flow_features import options_menu
from custom_components.bticino_c300x.const import CONF_DEVICE_UI_ENABLED
from custom_components.bticino_c300x.display_alerts import async_send_display_alert
from custom_components.bticino_c300x.display_patch_sync import (
    async_apply_display_setting,
)
from custom_components.bticino_c300x.display_support import (
    DISPLAY_SUPPORTED,
    device_display_support,
    entry_display_supported,
    remember_display_support,
)

CAPABILITIES = {
    "display_bridge": {"supported": False}, "display_alerts": False,
    "maintenance": {"supported": True, "qml_patch": False, "qml_restore": False},
}
INFO = {"model": "C100X", "display_kind": "qt5_ondisk", "capabilities": CAPABILITIES}


def entry():
    return SimpleNamespace(
        entry_id="c100x", data={}, update_listeners=[],
        options=MappingProxyType({CONF_DEVICE_UI_ENABLED: True, "dashboard_pages": [
            {"name": "Lights", "order": 0},
        ]}),
        runtime_data=SimpleNamespace(
            agent_info=INFO, capabilities=CAPABILITIES,
            qml_patch_status={"patched": True}, resources=SimpleNamespace(),
        ),
    )


def test_saved_preferences_and_stale_patch_status_do_not_enable_display():
    device = entry()
    assert entry_device_ui_configured(device) is True
    assert not entry_device_ui_enabled(device)
    assert "display" not in options_menu(device)
    assert "dashboard_alarm" in options_menu(device)
    assert display_menu(device) == ["dashboard_alarm"]


def test_no_notify_registration_bridge_or_patch_io_for_unsupported_display(monkeypatch):
    device = entry()
    setup = AsyncMock(side_effect=AssertionError("unexpected notify setup"))
    monkeypatch.setattr(notify, "async_setup_component", setup)
    asyncio.run(notify.async_setup_notify(None, device))
    asyncio.run(runtime_manager._async_configure_display_bridge(None, device, object()))
    assert asyncio.run(async_apply_display_setting(None, device)) is False
    assert runtime_manager._async_track_display_bridge_updates(None, device) is None
    assert device.runtime_data.resources.display_bridge_registration_pending is False
    with pytest.raises(ServiceValidationError, match="disabled"):
        asyncio.run(async_send_display_alert(None, device, "test"))
    setup.assert_not_called()


@pytest.mark.parametrize("info,model", [(INFO, "C100X"), ({"model": "C300X"}, "C300X")])
def test_notification_refusals_name_the_model_of_the_entry(info, model):
    device = entry()
    device.runtime_data.agent_info = info
    with pytest.raises(ServiceValidationError, match=f"^Invalid {model} display notification: "):
        asyncio.run(async_send_display_alert(None, device, "test", data={"mode": "unknown"}))
    with pytest.raises(ServiceValidationError, match=f"^Invalid {model} display notification: "):
        asyncio.run(async_send_display_alert(None, device, "test", data={"display": False}))
    service = notify.C300XNotificationService.__new__(notify.C300XNotificationService)
    service.closed, service.entry = False, device
    with pytest.raises(ServiceValidationError, match=f"^Invalid {model} display notification: "):
        asyncio.run(service.async_send_message("test", data={"mode": "unknown"}))
    if model == "C100X":
        with pytest.raises(ServiceValidationError, match="^C100X display integration is disabled$"):
            asyncio.run(async_send_display_alert(None, device, "test"))


@pytest.mark.parametrize("info,expected", [
    (INFO, "^C100X display alerts need the Home Assistant pages on the display. Activate them "
           "with Activate display pages on the device page and reload the integration before sending.$"),
    ({"model": "C300X"}, "^C300X display alerts are not available: the agent does not report them. "
                         "Reload the integration once the agent is reachable.$"),
])
def test_missing_display_alerts_name_the_display_mechanism_of_the_model(monkeypatch, info, expected):
    """A C100X has no Display patch; no text asks for an agent update."""
    device = entry()
    device.runtime_data.agent_info = info
    monkeypatch.setattr("custom_components.bticino_c300x.display_alerts.entry_device_ui_enabled",
                        lambda _entry: True)
    with pytest.raises(ServiceValidationError, match=expected) as refusal:
        asyncio.run(async_send_display_alert(None, device, "test"))
    assert "update" not in str(refusal.value).lower()


def test_remembered_exclusion_survives_offline_without_erasing_preferences():
    device = entry()
    before = dict(device.options)
    updates = []

    def update(target, *, data):
        updates.append(data)
        target.data = data

    hass = SimpleNamespace(config_entries=SimpleNamespace(async_update_entry=update))
    remember_display_support(hass, device, INFO)
    remember_display_support(hass, device, INFO)
    remember_display_support(hass, device, {"offline_error": "unreachable"})
    assert updates == [{DISPLAY_SUPPORTED: False}]
    device.runtime_data = None
    assert not entry_display_supported(device)
    assert not entry_device_ui_enabled(device)
    assert dict(device.options) == before
    remember_display_support(hass, device, {"capabilities": {"display_bridge": {"supported": True}}})
    assert entry_display_supported(device)


@pytest.mark.parametrize("setup", [
    INFO, {"model": "C100X"}, {"capabilities": CAPABILITIES},
])
def test_setup_skips_display_and_never_accepts_an_enabled_submission(setup):
    flow = config_flow.BticinoC300XConfigFlow()
    flow._setup_feature_data = {"video_enabled": True}
    flow._setup_agent_info = setup

    async def create(_errors):
        return flow._setup_dashboard_input

    flow._async_create_setup_entry_from_dashboard = create
    result = asyncio.run(flow.async_step_user_dashboard({CONF_DEVICE_UI_ENABLED: True}))
    assert result[CONF_DEVICE_UI_ENABLED] is False


def test_setup_identity_read_caches_capabilities(monkeypatch):
    flow = _bootstrap_flow(monkeypatch, model="C100X")
    flow._c100x_confirmed = True
    config_flow._async_agent_ready_for_setup.return_value.update(INFO)

    assert asyncio.run(flow.async_step_bootstrap_install({}))["step_id"] == "user_features"
    assert flow._setup_unique_id == _STATION.replace("-", "")
    assert flow._setup_agent_info["capabilities"] == CAPABILITIES
    assert device_display_support(flow._setup_agent_info) is False


@pytest.mark.parametrize("step", [
    "dashboard", "dashboard_pages", "dashboard_entity_display", "dashboard_page_list", "page_new",
])
def test_direct_options_steps_cannot_enable_or_edit_unsupported_display(step):
    from test_display_settings import _OptionsAreas
    from test_executor import run

    device = entry()
    before = dict(device.options)
    flow = _OptionsAreas(device)._flow()
    result = run(getattr(flow, "async_step_" + step)({CONF_DEVICE_UI_ENABLED: True}))
    assert result["type"] == "abort"
    assert result["reason"] == "unsupported_display"
    assert dict(device.options) == before


def test_reconfigure_skips_unsupported_display_without_erasing_saved_layouts():
    device = entry()
    flow = config_flow.BticinoC300XConfigFlow()
    flow._get_reconfigure_entry = lambda: device
    flow._reconfigure_feature_data = {"video_enabled": True}

    async def finish(_defaults, _errors):
        return flow._reconfigure_dashboard_input

    flow._async_finish_reconfigure_from_dashboard = finish
    result = asyncio.run(flow.async_step_reconfigure_dashboard())
    assert result["dashboard_pages"] == device.options["dashboard_pages"]
    assert not entry_device_ui_enabled(device)


def test_unknown_older_agent_keeps_existing_behavior():
    device = entry()
    device.runtime_data = None
    assert entry_display_supported(device)
    assert entry_device_ui_enabled(device)
    assert device_display_support({}) is None


CONFIRMED = {
    **CAPABILITIES, "display_bridge": {"supported": True}, "display_alerts": True,
    "c100x_display": {"supported": True, "status_known": True, "phase": "installed", "confirmed": True},
}


@pytest.mark.parametrize("c100x_display,expected", [
    ({"supported": True, "status_known": True, "phase": "installed", "confirmed": True}, True),
    ({"supported": True, "status_known": True, "phase": "trial", "confirmed": False}, False),
    ({"supported": True, "status_known": False, "phase": "unknown", "confirmed": False}, None),
    (None, False),
])
def test_c100x_display_counts_once_its_adapter_is_confirmed(c100x_display, expected):
    capabilities = {**CONFIRMED, "c100x_display": c100x_display}
    if c100x_display is None:
        del capabilities["c100x_display"]
    assert device_display_support({**INFO, "capabilities": capabilities}) is expected
    # The bridge must agree: a confirmed status without it is not enough.
    capabilities["display_bridge"] = {"supported": False}
    assert device_display_support({**INFO, "capabilities": capabilities}) is (None if expected is None else False)


def test_first_confirmation_switches_the_device_ui_setting_on():
    device = entry()
    device.options = MappingProxyType({CONF_DEVICE_UI_ENABLED: False})
    updates = []

    def update(target, *, data, options=None):
        updates.append((data, options))
        target.data = data
        if options is not None:
            target.options = MappingProxyType(options)

    hass = SimpleNamespace(config_entries=SimpleNamespace(async_update_entry=update))
    remember_display_support(hass, device, INFO)
    assert updates == [({DISPLAY_SUPPORTED: False}, None)]
    confirmed = {**INFO, "capabilities": CONFIRMED}
    device.runtime_data.agent_info = confirmed
    device.runtime_data.capabilities = CONFIRMED
    remember_display_support(hass, device, confirmed)
    assert updates[-1] == ({DISPLAY_SUPPORTED: True}, {CONF_DEVICE_UI_ENABLED: True})
    assert entry_device_ui_enabled(device)
    # Only the change to confirmed does it; a later off stays off.
    device.options = MappingProxyType({CONF_DEVICE_UI_ENABLED: False})
    remember_display_support(hass, device, confirmed)
    assert len(updates) == 2
    assert not entry_device_ui_enabled(device)
    # An unknown status keeps the remembered fact.
    unknown = {**CONFIRMED, "c100x_display": {"supported": True, "status_known": False}}
    remember_display_support(hass, device, {**INFO, "capabilities": unknown})
    assert len(updates) == 2


@pytest.mark.parametrize("model,offered", [("C100X", False), ("C300X", True)])
def test_home_button_layout_is_offered_only_where_the_display_patch_uses_it(model, offered):
    from test_display_settings import _OptionsAreas
    from test_executor import run

    device = entry()
    # The agent of a C300X offers the Display patch; that of a C100X does not.
    capabilities = CONFIRMED if model == "C100X" else {
        **CONFIRMED, "maintenance": {"supported": True, "qml_patch": True, "qml_restore": True},
    }
    device.runtime_data.agent_info = {"model": model, "capabilities": capabilities}
    device.runtime_data.capabilities = capabilities
    device.runtime_data.qml_patch_status = {}
    device.options = MappingProxyType({**device.options, "dashboard_dynamic_homepage": False})
    areas = _OptionsAreas(device)
    form = run(areas._flow().async_step_dashboard())
    assert form["type"] == "form"
    fields = {str(key) for key in form["data_schema"].schema}
    assert ("dashboard_dynamic_homepage" in fields) is offered
    assert "dashboard_navigation" in fields
    # Saving the C100X form keeps the hidden C300X value as it was.
    assert run(areas._flow().async_step_dashboard({CONF_DEVICE_UI_ENABLED: True}))["type"] == "menu"
    assert device.options["dashboard_dynamic_homepage"] is False


def _flow_after_verified_retry(monkeypatch, display_kind):
    """The installer supplies the display kind, but cannot replace agent verification."""
    installer = AsyncMock(side_effect=lambda request, **keys: replace(
        _installed(request, **keys), display_kind=display_kind,
    ))
    flow = _bootstrap_flow(monkeypatch, installer, model="")
    flow._c100x_confirmed = display_kind == "qt5_ondisk"
    read = config_flow._async_agent_ready_for_setup
    read.side_effect = [C300XAgentApiConnectionError("offline"), read.return_value]
    migrate = config_flow.async_migrate_legacy_mqtt_for_connection

    failed = asyncio.run(flow.async_step_bootstrap_install({}))
    assert failed["step_id"] == "bootstrap_verify"
    assert failed["errors"] == {"base": "device_install_verify_failed"}
    assert flow._setup_agent_info == {}
    migrate.assert_not_awaited()

    assert asyncio.run(flow.async_step_bootstrap_verify({}))["step_id"] == "user_features"
    installer.assert_awaited_once()
    assert flow._setup_agent_info["device_id"] == _STATION
    assert flow._setup_agent_info["display_kind"] == display_kind
    return flow, migrate


@pytest.mark.parametrize("display_kind", ["qt4_ondisk", "qt5_rcc"])
def test_a_c300x_keeps_its_mqtt_migration_after_verification(monkeypatch, display_kind):
    flow, migrate = _flow_after_verified_retry(monkeypatch, display_kind)
    migrate.assert_awaited_once()
    assert flow._setup_agent_info["model"] == "C300X"


def test_a_c100x_skips_the_c300x_steps_after_verification(monkeypatch):
    flow, migrate = _flow_after_verified_retry(monkeypatch, "qt5_ondisk")
    migrate.assert_not_awaited()
    assert flow._setup_agent_info["model"] == "C100X"
    flow._setup_feature_data = {"video_enabled": True}

    async def create(_errors):
        return flow._setup_dashboard_input

    flow._async_create_setup_entry_from_dashboard = create
    result = asyncio.run(flow.async_step_user_dashboard())
    assert result[CONF_DEVICE_UI_ENABLED] is False
    flow._setup_dashboard_input = {CONF_DEVICE_UI_ENABLED: True}
    assert asyncio.run(flow.async_step_user_dashboard_pages())["reason"] == "unsupported_display"


def test_the_agent_s_own_answer_is_not_overwritten_by_the_installer_s_read(monkeypatch):
    flow = config_flow.BticinoC300XConfigFlow()
    flow._setup_agent_info = {"model": "C300X", "display_kind": "qt5_rcc"}
    flow._note_installed_station(SimpleNamespace(display_kind="qt5_ondisk"))
    assert flow._setup_agent_info == {"model": "C300X", "display_kind": "qt5_rcc"}
    flow._setup_agent_info = {}
    flow._note_installed_station(SimpleNamespace())
    assert flow._setup_agent_info == {}
