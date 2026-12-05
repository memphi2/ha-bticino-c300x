from __future__ import annotations

# ruff: noqa: E402, I001

import ast
import asyncio
from unittest.mock import AsyncMock
import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import pytest
import voluptuous as vol
import voluptuous_serialize
from homeassistant.helpers import aiohttp_client
from homeassistant.data_entry_flow import AbortFlow

from custom_components.bticino_c300x.config_flow_qml import (  # noqa: E402
    async_qml_patch_description_placeholders as _async_qml_patch_description_placeholders,
)
from custom_components.bticino_c300x.config_flow_qml import (  # noqa: E402
    qml_patch_status_label as _qml_patch_status_label,
)
from custom_components.bticino_c300x.config_flow import (  # noqa: E402
    BticinoC300XOptionsFlow,
    BticinoC300XConfigFlow,
    _agent_host,
    _alarm_entity_id,
    _actions_json,
    _agent_auth_input,
    _agent_auth_schema,
    _async_probe_agent,
    _bootstrap_install_schema,
    _clear_reconfigured_option_overrides,
    _connection_input,
    _current_connection_options,
    _current_feature_options,
    _feature_input,
    _feature_input_defaults,
    _non_empty_string,
    _initial_connection_input,
    _options_connection_schema,
    _options_features_schema,
    _reconfigure_connection_schema,
    _reconfigure_connection_schema_from_current,
    _reconfigure_features_schema,
    _reconfigure_features_schema_from_current,
    _reconfigure_unique_id,
    _setup_connection_schema,
    _setup_features_schema,
    _weather_entity_id,
)
from custom_components.bticino_c300x import config_flow as config_flow_module  # noqa: E402
from custom_components.bticino_c300x import config_flow_agent  # noqa: E402
from custom_components.bticino_c300x import config_schemas  # noqa: E402
from custom_components.bticino_c300x.api import C300XAgentApiConnectionError  # noqa: E402
from custom_components.bticino_c300x.config_flow_dashboard import (  # noqa: E402
    dashboard_entity_display_overrides as _dashboard_entity_display_overrides,
    dashboard_entity_display_schema as _dashboard_entity_display_schema,
    dashboard_entity_ids as _dashboard_entity_ids,
    _dashboard_entity_name_display,
    _dashboard_entity_secondary_info,
    dashboard_input_defaults as _dashboard_input_defaults,
    dashboard_schema as _dashboard_schema,
)
from custom_components.bticino_c300x.config_schemas import (  # noqa: E402
    stair_light_n as _stair_light_n,
    stair_light_p as _stair_light_p,
)
from custom_components.bticino_c300x.const import (  # noqa: E402
    CONF_ACTIONS,
    CONF_STATION_ID,
    CONF_ACTIONS_JSON,
    CONF_AGENT_TOKEN,
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_BOOTSTRAP_INSTALL_AGENT,
    CONF_ALARM_ENTITY_ID,
    CONF_ALARM_PAGE_ENTITY_ID,
    CONF_BOOTSTRAP_SSH_PASSWORD,
    CONF_BOOTSTRAP_SSH_USERNAME,
    CONF_CALLBACK_BASE_URL,
    CONF_CREATE_HOMEASSISTANT_USER,
    CONF_DISPLAY_SETTING_PENDING,
    CONF_DASHBOARD_DYNAMIC_HOMEPAGE,
    CONF_DASHBOARD_ENTITIES,
    CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES,
    CONF_DASHBOARD_PAGES,
    CONF_DASHBOARD_PREVENT_RETURN,
    CONF_DEVICE_ACTIVATION_FLOW_ACTION,
    CONF_DEVICE_ACTIVATION_ITEM_ADDRESS,
    CONF_DEVICE_ACTIVATION_ITEM_ID,
    CONF_DEVICE_ACTIVATION_ITEM_NAME,
    CONF_DEVICE_ACTIVATION_ITEM_TYPE,
    CONF_DEVICE_ACTIVATION_MODE,
    CONF_DEVICE_ACTIVATIONS,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P,
    CONF_DEVICE_UI_ENABLED,
    CONF_DOOR_AUDIO_LEVEL_DB,
    CONF_MAINTENANCE_TOKEN,
    CONF_NATIVE_TWO_WAY_AUDIO,
    CONF_EVENT_WEBHOOK_TOKEN,
    CONF_AUDIO_FINE_GAIN_DB,
    CONF_ROTATE_SHARED_SECRET,
    CONF_SHARED_SECRET,
    CONF_VIDEO_ENABLED,
    CONF_VIDEO_PORT,
    CONF_VIDEO_STREAM_PATH,
    CONF_WEATHER_ENTITY_ID,
    CONF_WEBRTC_ICE_POLICY,
    DEFAULT_DOOR_AUDIO_LEVEL_DB,
    DEFAULT_AUDIO_FINE_GAIN_DB,
    DEFAULT_STAIR_LIGHT_N,
    DEFAULT_STAIR_LIGHT_P,
    DEFAULT_VIDEO_STREAM_PATH,
    DEFAULT_WEBRTC_ICE_POLICY,
    DEVICE_ACTIVATION_FLOW_ACTION_ADD,
    DEVICE_ACTIVATION_FLOW_ACTION_DONE,
    DEVICE_ACTIVATION_MODE_AUTO,
    DEVICE_ACTIVATION_MODE_MANUAL,
)
from homeassistant.const import CONF_NAME  # noqa: E402


@pytest.fixture(autouse=True)
def authenticated_connection_boundary(monkeypatch):
    """Wizard layout tests assume a reachable agent; auth has separate regressions."""
    from custom_components.bticino_c300x import config_flow_auth

    async def validate(_hass, _connection):
        # A 3.1 agent always names its station.
        return {"device_id": "c300x-0123456789ab"}, {}

    monkeypatch.setattr(config_flow_auth, "async_validate_connection", validate)

    async def validate_entry(_hass, _entry, _connection):
        return {}, {}

    monkeypatch.setattr(config_flow_auth, "async_validate_entry_connection", validate_entry)
    from custom_components.bticino_c300x import config_flow_inventory
    from custom_components.bticino_c300x.station_inventory import StationInventory

    labels = json.loads((Path(config_flow_module.__file__).parent / "strings.json").read_text())[
        "selector"]["inventory_text"]["options"]
    monkeypatch.setattr(config_flow_inventory, "async_inventory_page", AsyncMock(
        return_value=(StationInventory(), labels)))


def test_probe_agent_requires_event_subscription_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(aiohttp_client, "async_get_clientsession", lambda _hass: object())

    class FakeApi:
        def __init__(
            self,
            _session: object,
            base_url: str,
            token: str,
        ) -> None:
            calls.append(f"api:{base_url}:{token}")

        async def async_validate_setup(self) -> dict[str, object]:
            calls.append("capabilities")
            return {"device_id": "c300x-test"}

        async def async_self_test(self) -> dict[str, object]:
            calls.append("self_test")
            return {"ok": True, "checks": {}}

        async def async_list_event_subscriptions(self) -> dict[str, object]:
            calls.append("subscriptions")
            raise C300XAgentApiConnectionError("device agent returned HTTP 404")

    monkeypatch.setattr(config_flow_agent, "C300XAgentApi", FakeApi)

    result = asyncio.run(
        _async_probe_agent(
            SimpleNamespace(),
            {
                CONF_AGENT_HOST: "c300x.local",
                CONF_AGENT_PORT: 8091,
            },
            api_token="agent-token",
        )
    )

    assert result == "missing"
    assert calls == [
        "api:http://c300x.local:8091:agent-token",
        "capabilities",
        "self_test",
        "subscriptions",
    ]


def test_stair_light_address_parts_match_firmware_default() -> None:
    result = _feature_input(
        {
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: DEFAULT_STAIR_LIGHT_P,
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: DEFAULT_STAIR_LIGHT_N,
        }
    )[0]

    assert result[CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P] == "01"
    assert result[CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N] == "00"


def test_stair_light_address_parts_preserve_parts() -> None:
    result = _feature_input(
        {
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: "02",
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: "01",
        }
    )[0]

    assert result[CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P] == "02"
    assert result[CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N] == "01"


@pytest.mark.parametrize(
    ("validator", "value"),
    [
        (_stair_light_p, "100"),
        (_stair_light_p, "A1"),
        (_stair_light_n, "100"),
        (_stair_light_n, "A1"),
    ],
)
def test_stair_light_address_parts_reject_invalid_values(
    validator: Callable[[object], str],
    value: str,
) -> None:
    with pytest.raises(vol.Invalid):
        validator(value)


def test_feature_schemas_are_serializable_for_home_assistant_forms() -> None:
    """Keep visible form schemas compatible with HA data-entry-flow JSON output."""

    voluptuous_serialize.convert(_setup_features_schema(False))
    voluptuous_serialize.convert(_reconfigure_features_schema(False))


def test_feature_input_persists_valid_webrtc_ice_policy() -> None:
    result = _feature_input(
        {CONF_VIDEO_ENABLED: True, CONF_WEBRTC_ICE_POLICY: "prefer_ipv4_ula"}
    )[0]

    assert result[CONF_WEBRTC_ICE_POLICY] == "prefer_ipv4_ula"


def test_feature_input_rejects_unknown_webrtc_ice_policy() -> None:
    result = _feature_input(
        {CONF_VIDEO_ENABLED: True, CONF_WEBRTC_ICE_POLICY: "bogus"}
    )[0]

    assert result[CONF_WEBRTC_ICE_POLICY] == DEFAULT_WEBRTC_ICE_POLICY


def test_feature_input_defaults_webrtc_ice_policy_when_media_disabled() -> None:
    result = _feature_input(
        {CONF_VIDEO_ENABLED: False, CONF_WEBRTC_ICE_POLICY: "ipv4_only"}
    )[0]

    assert result[CONF_WEBRTC_ICE_POLICY] == DEFAULT_WEBRTC_ICE_POLICY


def test_current_feature_options_reads_and_normalizes_webrtc_ice_policy() -> None:
    good = SimpleNamespace(data={CONF_WEBRTC_ICE_POLICY: "ipv4_only"}, options={})
    bad = SimpleNamespace(data={CONF_WEBRTC_ICE_POLICY: "bogus"}, options={})

    assert _current_feature_options(good)[CONF_WEBRTC_ICE_POLICY] == "ipv4_only"
    assert (
        _current_feature_options(bad)[CONF_WEBRTC_ICE_POLICY]
        == DEFAULT_WEBRTC_ICE_POLICY
    )


def test_reconfigure_features_schema_threads_webrtc_ice_policy_default() -> None:
    # The reconfigure error re-display must preserve the chosen policy rather
    # than silently resetting it to the default (see config_flow.py).
    schema = _reconfigure_features_schema(
        True, default_webrtc_ice_policy="prefer_ipv4_ula"
    )

    assert schema({})[CONF_WEBRTC_ICE_POLICY] == "prefer_ipv4_ula"


def test_options_features_schema_threads_webrtc_ice_policy_default() -> None:
    schema = _options_features_schema(
        SimpleNamespace(data={}, options={}),
        video_enabled=True,
        webrtc_ice_policy="prefer_ipv4_ula",
    )

    assert schema({})[CONF_WEBRTC_ICE_POLICY] == "prefer_ipv4_ula"


def test_setup_features_schema_defaults_webrtc_ice_policy_to_prefer_ipv4_ula() -> None:
    assert DEFAULT_WEBRTC_ICE_POLICY == "prefer_ipv4_ula"
    assert (
        _setup_features_schema(True)({})[CONF_WEBRTC_ICE_POLICY]
        == DEFAULT_WEBRTC_ICE_POLICY
    )


def test_non_empty_string_strips_input() -> None:
    assert _non_empty_string(" token ") == "token"


def test_non_empty_string_rejects_blank_input() -> None:
    with pytest.raises(vol.Invalid):
        _non_empty_string(" ")


def test_agent_host_strips_input() -> None:
    assert _agent_host(" c300x-agent.local ") == "c300x-agent.local"


def test_agent_host_rejects_blank_input() -> None:
    with pytest.raises(vol.Invalid):
        _agent_host(" ")


def test_connection_input_rejects_blank_agent_host() -> None:
    data, errors = _connection_input(
        {
            CONF_NAME: "BTicino C300X",
            CONF_AGENT_HOST: "   ",
            CONF_AGENT_PORT: 8091,
            CONF_AGENT_TOKEN: "",
        },
        include_name=True,
    )

    assert errors == {CONF_AGENT_HOST: "invalid_agent_host"}
    assert data[CONF_AGENT_HOST] == ""


def test_connection_input_allows_blank_agent_token_for_no_auth_entries() -> None:
    data, errors = _connection_input(
        {
            CONF_AGENT_HOST: " c300x-agent.local ",
            CONF_AGENT_PORT: 8091,
            CONF_AGENT_TOKEN: "   ",
            CONF_MAINTENANCE_TOKEN: "",
        }
    )

    assert errors == {}
    assert data[CONF_AGENT_HOST] == "c300x-agent.local"
    assert data[CONF_AGENT_TOKEN] == ""
    assert data[CONF_CALLBACK_BASE_URL] == ""


def test_connection_input_coerces_none_maintenance_token_and_name() -> None:
    data, errors = _connection_input(
        {
            CONF_NAME: None,
            CONF_AGENT_HOST: "c300x-agent.local",
            CONF_AGENT_PORT: 8091,
            CONF_AGENT_TOKEN: "",
            CONF_MAINTENANCE_TOKEN: None,
        },
        include_name=True,
    )

    assert errors == {}
    assert data[CONF_MAINTENANCE_TOKEN] == "None"
    assert data[CONF_NAME] == "None"


def test_connection_input_accepts_callback_base_url_override() -> None:
    data, errors = _connection_input(
        {
            CONF_AGENT_HOST: "c300x-agent.local",
            CONF_AGENT_PORT: 8091,
            CONF_AGENT_TOKEN: "",
            CONF_MAINTENANCE_TOKEN: "",
            CONF_CALLBACK_BASE_URL: " http://192.0.2.10:8123/ ",
        }
    )

    assert errors == {}
    assert data[CONF_CALLBACK_BASE_URL] == "http://192.0.2.10:8123"


@pytest.mark.parametrize(
    "value",
    [
        "ftp://192.0.2.10:8123",
        "http://homeassistant.local:8123",
        "http://127.0.0.1:8123",
        "http://[fe80::1]:8123",
    ],
)
def test_connection_input_rejects_unsafe_callback_base_url(value: str) -> None:
    data, errors = _connection_input(
        {
            CONF_AGENT_HOST: "c300x-agent.local",
            CONF_AGENT_PORT: 8091,
            CONF_AGENT_TOKEN: "",
            CONF_MAINTENANCE_TOKEN: "",
            CONF_CALLBACK_BASE_URL: value,
        }
    )

    assert errors == {CONF_CALLBACK_BASE_URL: "invalid_callback_base_url"}
    assert data[CONF_CALLBACK_BASE_URL] == ""


def test_initial_connection_input_collects_no_tokens_or_feature_fields() -> None:
    data, errors = _initial_connection_input(
        {
            CONF_NAME: "BTicino C300X",
            CONF_AGENT_HOST: " c300x-agent.local ",
            CONF_AGENT_PORT: 8091,
        },
        include_name=True,
    )

    assert errors == {}
    assert data == {
        CONF_NAME: "BTicino C300X",
        CONF_AGENT_HOST: "c300x-agent.local",
        CONF_AGENT_PORT: 8091,
        CONF_CALLBACK_BASE_URL: "",
    }


def test_initial_connection_input_collects_callback_base_url() -> None:
    data, errors = _initial_connection_input(
        {
            CONF_NAME: "BTicino C300X",
            CONF_AGENT_HOST: "c300x-agent.local",
            CONF_AGENT_PORT: 8091,
            CONF_CALLBACK_BASE_URL: "http://192.0.2.10:8123",
        },
        include_name=True,
    )

    assert errors == {}
    assert data[CONF_CALLBACK_BASE_URL] == "http://192.0.2.10:8123"


def test_agent_auth_requires_token_only_after_auth_challenge() -> None:
    data, errors = _agent_auth_input(
        {
            CONF_AGENT_TOKEN: "",
        },
        require_agent_token=True,
    )
    optional_data, optional_errors = _agent_auth_input(
        {
            CONF_AGENT_TOKEN: "",
        },
        require_agent_token=False,
    )

    assert errors == {CONF_AGENT_TOKEN: "required"}
    assert data == {CONF_AGENT_TOKEN: "", CONF_MAINTENANCE_TOKEN: ""}
    assert optional_errors == {}
    assert optional_data[CONF_AGENT_TOKEN] == ""


def test_alarm_entity_id_accepts_alarm_control_panel_entity() -> None:
    assert (
        _alarm_entity_id(" alarm_control_panel.Home ")
        == "alarm_control_panel.home"
    )


@pytest.mark.parametrize("value", ["light.entry", "alarm_control_panel.", "bad"])
def test_alarm_entity_id_rejects_non_alarm_entities(value: str) -> None:
    with pytest.raises(vol.Invalid):
        _alarm_entity_id(value)


def test_alarm_entity_id_allows_empty_value() -> None:
    assert _alarm_entity_id("") == ""


def test_weather_entity_id_accepts_weather_entity() -> None:
    assert _weather_entity_id(" weather.Home ") == "weather.home"


@pytest.mark.parametrize("value", ["sensor.outdoor_temperature", "weather.", "bad"])
def test_weather_entity_id_rejects_non_weather_entities(value: str) -> None:
    with pytest.raises(vol.Invalid):
        _weather_entity_id(value)


def test_weather_entity_id_allows_empty_value() -> None:
    assert _weather_entity_id("") == ""


def test_dashboard_entity_ids_accept_supported_entities() -> None:
    assert _dashboard_entity_ids(
        [
            " Switch.Entry ",
            "sensor.temperature",
            "switch.entry",
            "select.forwarding",
            "input_select.scene",
        ]
    ) == [
        "switch.entry",
        "sensor.temperature",
        "select.forwarding",
        "input_select.scene",
    ]


@pytest.mark.parametrize("value", ["update.tv", "sensor.", "bad"])
def test_dashboard_entity_ids_reject_unsupported_entities(value: str) -> None:
    with pytest.raises(vol.Invalid):
        _dashboard_entity_ids(value)


def test_dashboard_entity_ids_allows_empty_value() -> None:
    assert _dashboard_entity_ids("") == []
    assert _dashboard_entity_ids([]) == []


def test_dashboard_entity_display_overrides_accepts_valid_mapping() -> None:
    assert _dashboard_entity_display_overrides(
        {
            "sensor.temperature": {
                "name": "custom",
                "custom_name": "Outside",
                "secondary": "none",
            }
        }
    ) == {
        "sensor.temperature": {
            "name": "custom",
            "custom_name": "Outside",
            "secondary": "none",
        }
    }


@pytest.mark.parametrize(
    "value",
    [
        {"update.tv": {"name": "entity_id"}},
        {"sensor.temperature": {"name": "bad"}},
        {"sensor.temperature": {"name": "custom"}},
        {"sensor.temperature": {"secondary": "bad"}},
        "not a mapping",
    ],
)
def test_dashboard_entity_display_overrides_rejects_invalid_mapping(value: object) -> None:
    with pytest.raises(vol.Invalid):
        _dashboard_entity_display_overrides(value)


def test_dashboard_entity_display_field_modes_fall_back_to_safe_defaults() -> None:
    assert _dashboard_entity_name_display("bad") == "friendly_name"
    assert _dashboard_entity_secondary_info("bad") == "state"


def test_actions_json_is_stable_for_options_form() -> None:
    assert _actions_json({}) == ""
    assert (
        _actions_json({"b": {"service": "turn_on", "domain": "script"}})
        == '{\n  "b": {\n    "domain": "script",\n    "service": "turn_on"\n  }\n}'
    )


def test_setup_schema_defers_agent_tokens_to_auth_page() -> None:
    schema = _setup_connection_schema(
        "BTicino C300X",
        "c300x-agent.local",
        8091,
    )

    result = schema(
        {
            CONF_NAME: "Door panel",
            CONF_AGENT_HOST: "c300x-agent.local",
            CONF_AGENT_PORT: 8091,
            CONF_CALLBACK_BASE_URL: "",
        }
    )

    assert CONF_AGENT_TOKEN not in result
    assert CONF_DEVICE_ACTIVATION_MODE not in result
    assert result[CONF_CALLBACK_BASE_URL] == ""


def test_agent_auth_schema_keeps_tokens_on_second_setup_page() -> None:
    schema = _agent_auth_schema(require_agent_token=False)

    result = schema(
        {
            CONF_AGENT_TOKEN: "",
            CONF_MAINTENANCE_TOKEN: "",
        }
    )

    assert result[CONF_AGENT_TOKEN] == ""
    assert result[CONF_MAINTENANCE_TOKEN] == ""


def test_bootstrap_install_schema_collects_only_ephemeral_ssh_fields() -> None:
    schema = _bootstrap_install_schema()

    result = schema(
        {
            CONF_BOOTSTRAP_SSH_USERNAME: "root",
            CONF_BOOTSTRAP_SSH_PASSWORD: "temporary",
        }
    )

    assert result[CONF_BOOTSTRAP_SSH_USERNAME] == "root"
    assert result[CONF_BOOTSTRAP_SSH_PASSWORD] == "temporary"
    assert CONF_AGENT_TOKEN not in result
    assert CONF_DEVICE_UI_ENABLED not in result


def test_reconfigure_schema_preserves_defaults() -> None:
    connection_schema = _reconfigure_connection_schema(
        "c300x-agent.local",
        8091,
        "token",
        "",
        "http://192.0.2.10:8123",
    )
    feature_schema = _reconfigure_features_schema(
        True,
    )

    connection = connection_schema(
        {
            CONF_AGENT_HOST: "c300x-agent.local",
            CONF_AGENT_PORT: 8091,
            CONF_AGENT_TOKEN: "token",
            CONF_CALLBACK_BASE_URL: "http://192.0.2.10:8123",
        }
    )
    features = feature_schema({})

    assert connection[CONF_CALLBACK_BASE_URL] == "http://192.0.2.10:8123"
    assert CONF_ALARM_ENTITY_ID not in features
    assert CONF_WEATHER_ENTITY_ID not in features
    assert features[CONF_VIDEO_ENABLED] is True
    assert features[CONF_CREATE_HOMEASSISTANT_USER] is True
    assert features[CONF_DOOR_AUDIO_LEVEL_DB] == str(DEFAULT_DOOR_AUDIO_LEVEL_DB)
    assert features[CONF_AUDIO_FINE_GAIN_DB] == DEFAULT_AUDIO_FINE_GAIN_DB
    assert CONF_DEVICE_UI_ENABLED not in features


def test_setup_features_schema_keeps_initial_video_defaults() -> None:
    schema = _setup_features_schema(
        True,
    )

    result = schema({})

    assert CONF_ALARM_ENTITY_ID not in result
    assert CONF_WEATHER_ENTITY_ID not in result
    assert result[CONF_VIDEO_ENABLED] is True
    assert result[CONF_CREATE_HOMEASSISTANT_USER] is True
    assert result[CONF_DOOR_AUDIO_LEVEL_DB] == str(DEFAULT_DOOR_AUDIO_LEVEL_DB)
    assert result[CONF_AUDIO_FINE_GAIN_DB] == DEFAULT_AUDIO_FINE_GAIN_DB
    assert CONF_VIDEO_PORT not in result
    assert CONF_VIDEO_STREAM_PATH not in result
    assert CONF_DEVICE_UI_ENABLED not in result
    assert CONF_DASHBOARD_PREVENT_RETURN not in result
    assert CONF_DEVICE_ACTIVATION_MODE not in result
    assert CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P not in result
    assert CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N not in result


def test_feature_input_allows_clearing_gui_entities_and_actions() -> None:
    data, errors = _feature_input(
        {
            CONF_DEVICE_UI_ENABLED: True,
            CONF_ALARM_ENTITY_ID: "",
            CONF_WEATHER_ENTITY_ID: "",
            CONF_DASHBOARD_ENTITIES: [],
            CONF_ACTIONS_JSON: "",
            CONF_DASHBOARD_PREVENT_RETURN: True,
        }
    )

    assert errors == {}
    assert data[CONF_ALARM_ENTITY_ID] == ""
    assert data[CONF_ALARM_PAGE_ENTITY_ID] == ""
    assert data[CONF_WEATHER_ENTITY_ID] == ""
    assert data[CONF_DASHBOARD_ENTITIES] == []
    assert data[CONF_ACTIONS] == {}
    assert data[CONF_DASHBOARD_PREVENT_RETURN] is True


def test_dashboard_schema_serializes_gui_entity_selectors() -> None:
    schema = _setup_features_schema(
        True,
    )
    dashboard_schema = _dashboard_schema(default_device_ui_enabled=True)

    result = schema({})
    dashboard_result = dashboard_schema({})

    assert CONF_DEVICE_UI_ENABLED not in result
    assert CONF_ALARM_ENTITY_ID not in result
    assert CONF_WEATHER_ENTITY_ID not in result
    assert CONF_DASHBOARD_ENTITIES not in result
    assert dashboard_result[CONF_DEVICE_UI_ENABLED] is True
    assert dashboard_result[CONF_DASHBOARD_PREVENT_RETURN] is False


def test_feature_input_allows_empty_gui_optional_fields() -> None:
    data, errors = _feature_input(
        {
            CONF_DEVICE_UI_ENABLED: True,
            CONF_VIDEO_ENABLED: True,
        }
    )

    assert errors == {}
    assert data[CONF_ALARM_ENTITY_ID] == ""
    assert data[CONF_WEATHER_ENTITY_ID] == ""
    assert data[CONF_DASHBOARD_ENTITIES] == []
    assert data[CONF_ACTIONS] == {}
    assert data[CONF_DASHBOARD_PREVENT_RETURN] is False
    assert data[CONF_DASHBOARD_DYNAMIC_HOMEPAGE] is True
    assert data[CONF_VIDEO_PORT] == 6554
    assert data[CONF_VIDEO_STREAM_PATH] == DEFAULT_VIDEO_STREAM_PATH
    assert data[CONF_DOOR_AUDIO_LEVEL_DB] == DEFAULT_DOOR_AUDIO_LEVEL_DB
    assert data[CONF_AUDIO_FINE_GAIN_DB] == DEFAULT_AUDIO_FINE_GAIN_DB


def test_initial_feature_input_defaults_video_enabled() -> None:
    data, errors = _feature_input({}, default_video_enabled=True)

    assert errors == {}
    assert data[CONF_VIDEO_ENABLED] is True
    assert data[CONF_CREATE_HOMEASSISTANT_USER] is True
    assert data[CONF_DOOR_AUDIO_LEVEL_DB] == DEFAULT_DOOR_AUDIO_LEVEL_DB
    assert data[CONF_AUDIO_FINE_GAIN_DB] == DEFAULT_AUDIO_FINE_GAIN_DB


def test_native_camera_audio_requires_2026_11_even_for_saved_true_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from custom_components.bticino_c300x import config_flow_input

    monkeypatch.setattr(config_schemas, "HA_SUPPORTS_NATIVE_CAMERA_TWO_WAY_AUDIO", False)
    monkeypatch.setattr(config_flow_input, "HA_SUPPORTS_NATIVE_CAMERA_TWO_WAY_AUDIO", False)
    schema = config_schemas.setup_features_schema(default_video_enabled=True)
    assert CONF_NATIVE_TWO_WAY_AUDIO not in _schema_key_names(schema)
    data, errors = _feature_input(
        {CONF_VIDEO_ENABLED: True, CONF_NATIVE_TWO_WAY_AUDIO: True},
        default_video_enabled=True,
    )
    assert errors == {}
    assert data[CONF_NATIVE_TWO_WAY_AUDIO] is False


def test_native_camera_audio_is_optional_and_off_on_2026_11(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(config_schemas, "HA_SUPPORTS_NATIVE_CAMERA_TWO_WAY_AUDIO", True)
    schema = config_schemas.setup_features_schema(default_video_enabled=True)
    assert CONF_NATIVE_TWO_WAY_AUDIO in _schema_key_names(schema)
    assert schema({CONF_VIDEO_ENABLED: True})[CONF_NATIVE_TWO_WAY_AUDIO] is False


def test_feature_input_can_disable_homeassistant_user_creation() -> None:
    data, errors = _feature_input(
        {
            CONF_VIDEO_ENABLED: True,
            CONF_CREATE_HOMEASSISTANT_USER: False,
            CONF_DOOR_AUDIO_LEVEL_DB: "12",
            CONF_AUDIO_FINE_GAIN_DB: -10,
        },
        default_video_enabled=True,
    )

    assert errors == {}
    assert data[CONF_VIDEO_ENABLED] is True
    assert data[CONF_CREATE_HOMEASSISTANT_USER] is False
    assert data[CONF_DOOR_AUDIO_LEVEL_DB] == 12
    assert data[CONF_AUDIO_FINE_GAIN_DB] == -10


@pytest.mark.parametrize(("door", "fine"), [("4", 11), (-3, 0.5), (15, -11)])
def test_feature_input_rejects_audio_levels_outside_the_choices(door, fine) -> None:
    data, errors = _feature_input(
        {
            CONF_VIDEO_ENABLED: True,
            CONF_DOOR_AUDIO_LEVEL_DB: door,
            CONF_AUDIO_FINE_GAIN_DB: fine,
        },
        default_video_enabled=True,
    )

    assert errors == {
        CONF_DOOR_AUDIO_LEVEL_DB: "invalid_audio_level",
        CONF_AUDIO_FINE_GAIN_DB: "invalid_audio_level",
    }
    assert data[CONF_DOOR_AUDIO_LEVEL_DB] == DEFAULT_DOOR_AUDIO_LEVEL_DB
    assert data[CONF_AUDIO_FINE_GAIN_DB] == DEFAULT_AUDIO_FINE_GAIN_DB


def test_stair_light_on_time_is_saved_and_preserved_across_settings_sections() -> None:
    from custom_components.bticino_c300x.config_flow_activations import activation_settings_step

    key = "stair_light_on_time"
    entry = SimpleNamespace(data={}, options={key: 30})
    defaults = _current_feature_options(entry)
    assert defaults[key] == 30
    data, errors = _feature_input(_feature_input_defaults({}, defaults))
    assert not errors
    assert data[key] == 30
    schema = config_schemas.stair_light_schema(data)
    assert schema({})[key] == 30

    for value in (1.5, True, -1, 3601):
        _, errors = activation_settings_step({key: value}, data)
        assert errors == {key: "invalid_stair_light_on_time"}
    for value in (1.0, 0):
        updated, errors = activation_settings_step({key: value}, data)
        assert not errors
        assert updated[key] == int(value)


def test_feature_input_collects_activation_and_dashboard_errors() -> None:
    data, errors = _feature_input(
        {
            CONF_DEVICE_UI_ENABLED: True,
            CONF_DEVICE_ACTIVATION_MODE: "bad",
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: "A1",
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: "100",
            CONF_ACTIONS_JSON: "{bad-json",
            CONF_ALARM_ENTITY_ID: "light.entry",
            CONF_ALARM_PAGE_ENTITY_ID: "camera.tv",
            CONF_WEATHER_ENTITY_ID: "sensor.outdoor",
            CONF_DASHBOARD_ENTITIES: ["update.tv"],
            CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES: {
                "sensor.temperature": {"name": "bad"}
            },
        }
    )

    assert errors == {
        CONF_DEVICE_ACTIVATION_MODE: "invalid_device_activation_mode",
        CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: "invalid_stair_light_part",
        CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: "invalid_stair_light_part",
        CONF_ACTIONS_JSON: "invalid_action_map",
        CONF_ALARM_ENTITY_ID: "invalid_alarm_entity",
        CONF_ALARM_PAGE_ENTITY_ID: "invalid_alarm_page_entity",
        CONF_WEATHER_ENTITY_ID: "invalid_weather_entity",
        CONF_DASHBOARD_ENTITIES: "invalid_dashboard_entities",
        "base": "invalid_dashboard_entity_display_overrides",
    }
    assert data[CONF_DEVICE_ACTIVATION_MODE] == DEVICE_ACTIVATION_MODE_AUTO
    assert data[CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P] == DEFAULT_STAIR_LIGHT_P
    assert data[CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N] == DEFAULT_STAIR_LIGHT_N
    assert data[CONF_ACTIONS] == {}
    assert data[CONF_ALARM_ENTITY_ID] == ""
    assert data[CONF_ALARM_PAGE_ENTITY_ID] == ""
    assert data[CONF_WEATHER_ENTITY_ID] == ""
    assert data[CONF_DASHBOARD_ENTITIES] == []
    assert data[CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES] == {}


def test_feature_input_disables_homeassistant_user_when_media_disabled() -> None:
    data, errors = _feature_input(
        {
            CONF_VIDEO_ENABLED: False,
            CONF_CREATE_HOMEASSISTANT_USER: True,
            CONF_DOOR_AUDIO_LEVEL_DB: 99,
            CONF_AUDIO_FINE_GAIN_DB: -99,
        },
        default_video_enabled=True,
    )

    assert errors == {}
    assert data[CONF_VIDEO_ENABLED] is False
    assert data[CONF_CREATE_HOMEASSISTANT_USER] is False
    assert data[CONF_DOOR_AUDIO_LEVEL_DB] == DEFAULT_DOOR_AUDIO_LEVEL_DB
    assert data[CONF_AUDIO_FINE_GAIN_DB] == DEFAULT_AUDIO_FINE_GAIN_DB


def test_feature_input_keeps_selected_gui_features() -> None:
    data, errors = _feature_input(
        {
            CONF_DEVICE_UI_ENABLED: True,
            CONF_ALARM_ENTITY_ID: "alarm_control_panel.home",
            CONF_ALARM_PAGE_ENTITY_ID: "input_button.entry",
            CONF_WEATHER_ENTITY_ID: "weather.home",
            CONF_DASHBOARD_ENTITIES: ["switch.entry", "sensor.temperature"],
            CONF_ACTIONS_JSON: '{"standby":{"domain":"button","service":"press"}}',
            CONF_DASHBOARD_PREVENT_RETURN: False,
            CONF_DASHBOARD_DYNAMIC_HOMEPAGE: False,
        }
    )

    assert errors == {}
    assert data[CONF_ALARM_ENTITY_ID] == "alarm_control_panel.home"
    assert data[CONF_ALARM_PAGE_ENTITY_ID] == "input_button.entry"
    assert data[CONF_WEATHER_ENTITY_ID] == "weather.home"
    assert data[CONF_DASHBOARD_ENTITIES] == ["switch.entry", "sensor.temperature"]
    assert data[CONF_ACTIONS] == {
        "standby": {
            "data": {},
            "domain": "button",
            "service": "press",
            "target": {},
        }
    }
    assert data[CONF_DASHBOARD_PREVENT_RETURN] is False
    assert data[CONF_DASHBOARD_DYNAMIC_HOMEPAGE] is False


@pytest.mark.parametrize(
    ("choice", "stored"),
    [("stock", True), ("side_by_side", False), (True, True), (False, False)],
)
@pytest.mark.parametrize("device_ui_enabled", [True, False])
def test_feature_input_stores_the_picked_home_page_layout(
    choice: object, stored: bool, device_ui_enabled: bool
) -> None:
    """The form's choice is stored as picked; no save forces the stock layout."""

    data, errors = _feature_input(
        {CONF_DEVICE_UI_ENABLED: device_ui_enabled, CONF_DASHBOARD_DYNAMIC_HOMEPAGE: choice}
    )

    assert errors == {}
    assert data[CONF_DASHBOARD_DYNAMIC_HOMEPAGE] is stored


def test_feature_input_rejects_unsupported_alarm_page_entity() -> None:
    _data, errors = _feature_input(
        {
            CONF_DEVICE_UI_ENABLED: True,
            CONF_ALARM_PAGE_ENTITY_ID: "camera.tv",
        }
    )

    assert errors == {CONF_ALARM_PAGE_ENTITY_ID: "invalid_alarm_page_entity"}


@pytest.fixture(autouse=True)
def default_current_entries(monkeypatch):
    monkeypatch.setattr(BticinoC300XConfigFlow, "_async_current_entries", lambda self: [])


def test_bootstrap_stable_identity_duplicate_before_mutation(monkeypatch):
    flow = BticinoC300XConfigFlow()
    flow.hass = SimpleNamespace()
    flow._setup_connection = {CONF_AGENT_HOST: "C300X.local.", CONF_AGENT_PORT: 8091}
    entry = SimpleNamespace(unique_id="c300x-stable-id", data={}, options={
        CONF_AGENT_HOST: "c300x.local", CONF_AGENT_PORT: 8091,
    })
    flow._async_current_entries = lambda: [entry]

    async def set_id(*args, **kwargs):
        pass

    flow.async_set_unique_id = set_id
    flow._abort_if_unique_id_configured = lambda: None

    async def forbidden(*args, **kwargs):
        pytest.fail("duplicate setup must not touch device")

    monkeypatch.setattr(config_flow_module, "async_install_device_agent", forbidden)
    with pytest.raises(AbortFlow, match="already_configured"):
        asyncio.run(flow.async_step_bootstrap_install({
            CONF_BOOTSTRAP_SSH_USERNAME: "user", CONF_BOOTSTRAP_SSH_PASSWORD: "password",
        }))


def test_manual_setup_duplicate_aborts_before_agent_probe(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []
    flow = BticinoC300XConfigFlow()
    flow.hass = SimpleNamespace()

    async def async_set_unique_id(unique_id: str, **_kwargs: object) -> None:
        calls.append(f"unique:{unique_id}")

    def abort_if_unique_id_configured(**_kwargs: object) -> None:
        calls.append("abort")
        raise RuntimeError("duplicate")

    async def probe_agent(*_args: object, **_kwargs: object) -> str:
        calls.append("probe")
        return "missing"

    flow.async_set_unique_id = async_set_unique_id  # type: ignore[method-assign]
    flow._abort_if_unique_id_configured = abort_if_unique_id_configured  # type: ignore[method-assign]
    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow._async_probe_agent",
        probe_agent,
    )

    with pytest.raises(RuntimeError, match="duplicate"):
        asyncio.run(
            flow.async_step_user(
                {
                    CONF_NAME: "C300X",
                    CONF_AGENT_HOST: "c300x.local",
                    CONF_AGENT_PORT: 8091,
                }
            )
        )

    assert calls == ["unique:bticino_c300x:c300x.local:8091", "abort"]


def test_bootstrap_duplicate_aborts_before_device_install(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    flow = BticinoC300XConfigFlow()
    flow.hass = SimpleNamespace()
    flow._setup_connection = {
        CONF_NAME: "C300X",
        CONF_AGENT_HOST: "c300x.local",
        CONF_AGENT_PORT: 8091,
    }

    async def async_set_unique_id(unique_id: str, **_kwargs: object) -> None:
        calls.append(f"unique:{unique_id}")

    def abort_if_unique_id_configured(**_kwargs: object) -> None:
        calls.append("abort")
        raise RuntimeError("duplicate")

    async def install_agent(*_args: object, **_kwargs: object) -> None:
        calls.append("install")

    flow.async_set_unique_id = async_set_unique_id  # type: ignore[method-assign]
    flow._abort_if_unique_id_configured = abort_if_unique_id_configured  # type: ignore[method-assign]
    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow.async_install_device_agent",
        install_agent,
    )

    with pytest.raises(RuntimeError, match="duplicate"):
        asyncio.run(
            flow.async_step_bootstrap_install(
                {
                    CONF_BOOTSTRAP_SSH_USERNAME: "user",
                    CONF_BOOTSTRAP_SSH_PASSWORD: "password",
                }
            )
        )

    assert calls == ["unique:bticino_c300x:c300x.local:8091", "abort"]


def test_manual_setup_reachable_agent_creates_entry_after_dashboard_display(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    flow = BticinoC300XConfigFlow()
    flow.context = {}  # type: ignore[attr-defined]
    flow.hass = SimpleNamespace()

    async def async_set_unique_id(unique_id: str, **_kwargs: object) -> None:
        calls.append(f"unique:{unique_id}")

    def abort_if_unique_id_configured(**_kwargs: object) -> None:
        calls.append("abort_check")

    async def probe_agent(_hass: object, connection: dict[str, object]) -> str:
        calls.append(f"probe:{connection[CONF_AGENT_HOST]}")
        return "reachable"

    def create_entry(**kwargs: object) -> dict[str, object]:
        calls.append("create_entry")
        return {"type": "create_entry", **kwargs}

    flow.async_set_unique_id = async_set_unique_id  # type: ignore[method-assign]
    flow._abort_if_unique_id_configured = abort_if_unique_id_configured  # type: ignore[method-assign]
    flow.async_create_entry = create_entry  # type: ignore[method-assign]
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]
    flow._async_in_progress = lambda **_kwargs: []  # type: ignore[method-assign]
    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow._async_probe_agent",
        probe_agent,
    )
    async def agent_stable_unique_id(*_args: object, **_kwargs: object) -> None:
        return None

    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow._async_agent_stable_unique_id",
        agent_stable_unique_id,
    )

    auth_form = asyncio.run(
        flow.async_step_user(
            {
                CONF_NAME: "Door",
                CONF_AGENT_HOST: "c300x.local",
                CONF_AGENT_PORT: 8091,
                CONF_CALLBACK_BASE_URL: "http://192.0.2.10:8123",
            }
        )
    )
    feature_form = asyncio.run(
        flow.async_step_agent_auth(
            {
                CONF_AGENT_TOKEN: "agent-token",
                CONF_MAINTENANCE_TOKEN: "maintenance-token",
            }
        )
    )
    snapshot_form = asyncio.run(
        flow.async_step_user_features(
            {
                CONF_VIDEO_ENABLED: True,
                CONF_CREATE_HOMEASSISTANT_USER: True,
            }
        )
    )
    # With video on, the visitor image settings follow as a step of their own.
    assert snapshot_form["step_id"] == "user_visitor_snapshot"
    activation_form = asyncio.run(
        flow.async_step_user_visitor_snapshot(snapshot_form["data_schema"]({}))
    )
    alarm_form = asyncio.run(
        flow.async_step_user_device_activations(
            {CONF_DEVICE_ACTIVATION_FLOW_ACTION: DEVICE_ACTIVATION_FLOW_ACTION_DONE}
        )
    )
    dashboard_form = asyncio.run(
        flow.async_step_user_dashboard_alarm(
            {
                CONF_ALARM_ENTITY_ID: "alarm_control_panel.home",
                CONF_ALARM_PAGE_ENTITY_ID: "switch.stair_light",
            }
        )
    )
    pages_form = asyncio.run(
        flow.async_step_user_dashboard(
            {
                CONF_DEVICE_UI_ENABLED: True,
                CONF_DASHBOARD_DYNAMIC_HOMEPAGE: True,
            }
        )
    )
    entity_display_form = asyncio.run(
        flow.async_step_user_dashboard_pages(
            {
                "page_1": {
                    "weather_entity_id": "weather.home",
                    "entities": ["sensor.temperature"],
                }
            }
        )
    )
    result = asyncio.run(
        flow.async_step_user_dashboard_entity_display(
            entity_display_form["data_schema"]({
                "Status page \u203a Temperature": {
                    "Name": "Outside",
                    "Secondary line": "none",
                },
                "Alarm page \u203a Stair Light": {},
            })
        )
    )

    assert auth_form["step_id"] == "agent_auth"
    assert feature_form["step_id"] == "user_features"
    assert activation_form["step_id"] == "user_device_activations"
    # Alarmo has a step of its own right after the activations.
    assert alarm_form["step_id"] == "user_dashboard_alarm"
    assert dashboard_form["step_id"] == "user_dashboard"
    assert pages_form["step_id"] == "user_dashboard_pages"
    assert entity_display_form["step_id"] == "user_dashboard_entity_display"
    assert result["type"] == "create_entry"
    assert result["title"] == "Door"
    assert result["data"][CONF_AGENT_HOST] == "c300x.local"
    assert result["data"][CONF_AGENT_TOKEN] == "agent-token"
    assert result["data"][CONF_CALLBACK_BASE_URL] == "http://192.0.2.10:8123"
    assert result["data"][CONF_CREATE_HOMEASSISTANT_USER] is True
    assert result["data"][CONF_ALARM_ENTITY_ID] == "alarm_control_panel.home"
    assert result["data"][CONF_ALARM_PAGE_ENTITY_ID] == "switch.stair_light"
    assert result["data"][CONF_WEATHER_ENTITY_ID] == "weather.home"
    assert result["options"][CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES] == {
        "sensor.temperature": {
            "name": "custom",
            "custom_name": "Outside",
            "secondary": "none",
            "page": "C300X",
        }
    }
    assert result["options"][CONF_DASHBOARD_PAGES] == [{"name": "C300X", "order": 1}]
    # Every entity is named by the station: the entry stores its id from the start.
    assert result["data"][CONF_STATION_ID] == "c300x-0123456789ab"
    assert calls == [
        "unique:bticino_c300x:c300x.local:8091",
        "abort_check",
        "probe:c300x.local",
        # The station the agent names is the entry's identity.
        "unique:c300x0123456789ab",
        "abort_check",
        "create_entry",
    ]


def test_manual_setup_missing_agent_can_skip_installer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = BticinoC300XConfigFlow()
    flow.hass = SimpleNamespace()
    flow.async_set_unique_id = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: asyncio.sleep(0)
    )
    flow._abort_if_unique_id_configured = lambda **_kwargs: None  # type: ignore[method-assign]
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]

    async def probe_agent(_hass: object, _connection: dict[str, object]) -> str:
        return "missing"

    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow._async_probe_agent",
        probe_agent,
    )

    missing_form = asyncio.run(
        flow.async_step_user(
            {
                CONF_NAME: "Door",
                CONF_AGENT_HOST: "c300x.local",
                CONF_AGENT_PORT: 8091,
            }
        )
    )
    auth_form = asyncio.run(
        flow.async_step_agent_missing({CONF_BOOTSTRAP_INSTALL_AGENT: False})
    )

    assert missing_form["step_id"] == "agent_missing"
    assert auth_form["step_id"] == "agent_auth"
    assert flow._setup_agent_needs_token is False


@pytest.mark.parametrize("earlier_owed", [False, True])
def test_bootstrap_install_success_continues_to_feature_step(
    monkeypatch: pytest.MonkeyPatch, earlier_owed: bool,
) -> None:
    calls: list[str] = []
    flow = BticinoC300XConfigFlow()
    flow.context = {}  # type: ignore[attr-defined]
    flow.hass = SimpleNamespace()
    flow._setup_connection = {
        CONF_NAME: "Door",
        CONF_AGENT_HOST: "c300x.local",
        CONF_AGENT_PORT: 8091,
    }
    if earlier_owed:
        # An earlier install in this flow left the display step owed.
        flow._setup_connection["display_followup_pending"] = False
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]
    flow.async_set_unique_id = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: asyncio.sleep(0)
    )
    flow._abort_if_unique_id_configured = lambda **_kwargs: calls.append(  # type: ignore[method-assign]
        "abort_check"
    )

    async def install_agent(request: object, **kwargs: object) -> None:
        calls.append(
            "install:"
            f"{request.host}:{kwargs['api_token']}:{kwargs['maintenance_token']}"
        )

    async def ensure_installer_dependencies(_hass: object) -> None:
        calls.append("ensure_deps")

    async def probe_agent(
        _hass: object,
        connection: dict[str, object],
        *,
        api_token: str = "",
    ) -> str:
        calls.append(f"probe:{connection[CONF_AGENT_HOST]}:{api_token}")
        return "reachable"

    async def migrate_legacy(*_args: object, **_kwargs: object) -> None:
        calls.append("migrate")

    monkeypatch.setattr(
        config_flow_module.secrets,
        "token_urlsafe",
        lambda length: f"token-{length}",
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow.async_ensure_installer_dependencies",
        ensure_installer_dependencies,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow.async_install_device_agent",
        install_agent,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow._async_probe_agent",
        probe_agent,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow.async_migrate_legacy_mqtt_for_connection",
        migrate_legacy,
    )
    async def agent_stable_unique_id(*_args: object, **_kwargs: object) -> None:
        flow._setup_agent_info = {"device": {"model": "C300X"}}
        return None

    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow._async_agent_stable_unique_id",
        agent_stable_unique_id,
    )

    result = asyncio.run(
        flow.async_step_bootstrap_install(
            {
                CONF_BOOTSTRAP_SSH_USERNAME: "root",
                CONF_BOOTSTRAP_SSH_PASSWORD: "temporary",
            }
        )
    )

    assert result["step_id"] == "user_features"
    assert flow._setup_connection[CONF_AGENT_TOKEN] == "token-32"
    assert flow._setup_connection[CONF_MAINTENANCE_TOKEN] == "token-32"
    assert "display_followup_pending" not in flow._setup_connection
    assert calls == [
        "abort_check",
        "ensure_deps",
        "install:c300x.local:token-32:token-32",
        "probe:c300x.local:token-32",
        "migrate",
    ]


def test_manual_setup_invalid_connection_stays_on_user_form() -> None:
    flow = BticinoC300XConfigFlow()
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]

    result = asyncio.run(
        flow.async_step_user(
            {
                CONF_NAME: "Door",
                CONF_AGENT_HOST: "",
                CONF_AGENT_PORT: 8091,
                CONF_CALLBACK_BASE_URL: "",
            }
        )
    )

    assert result["step_id"] == "user"
    assert result["errors"] == {CONF_AGENT_HOST: "invalid_agent_host"}


def test_agent_missing_without_connection_returns_user_form() -> None:
    flow = BticinoC300XConfigFlow()
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]

    result = asyncio.run(flow.async_step_agent_missing({}))

    assert result["step_id"] == "user"


def test_agent_missing_choose_install_shows_the_login_form_when_the_install_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = BticinoC300XConfigFlow()
    flow.hass = SimpleNamespace()
    flow._setup_connection = {
        CONF_NAME: "Door",
        CONF_AGENT_HOST: "c300x.local",
        CONF_AGENT_PORT: 8091,
    }
    flow._async_abort_if_manual_setup_duplicate = AsyncMock()  # type: ignore[method-assign]
    monkeypatch.setattr(config_flow_module, "async_ensure_installer_dependencies", AsyncMock())
    monkeypatch.setattr(
        config_flow_module,
        "async_install_device_agent",
        AsyncMock(side_effect=config_flow_module.C300XDeviceInstallError("device_install_failed")),
    )
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]

    result = asyncio.run(
        flow.async_step_agent_missing({CONF_BOOTSTRAP_INSTALL_AGENT: True})
    )

    assert result["step_id"] == "bootstrap_install"
    assert result["errors"] == {"base": "device_install_failed"}


def test_bootstrap_install_reports_install_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = BticinoC300XConfigFlow()
    flow.hass = SimpleNamespace()
    flow._setup_connection = {
        CONF_NAME: "Door",
        CONF_AGENT_HOST: "c300x.local",
        CONF_AGENT_PORT: 8091,
    }
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]
    flow.async_set_unique_id = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: asyncio.sleep(0)
    )
    flow._abort_if_unique_id_configured = lambda **_kwargs: None  # type: ignore[method-assign]

    async def install_agent(*_args: object, **_kwargs: object) -> None:
        raise config_flow_module.C300XDeviceInstallError("ssh_auth_failed")

    async def ensure_installer_dependencies(_hass: object) -> None:
        return None

    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow.async_ensure_installer_dependencies",
        ensure_installer_dependencies,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow.async_install_device_agent",
        install_agent,
    )

    result = asyncio.run(
        flow.async_step_bootstrap_install(
            {
                CONF_BOOTSTRAP_SSH_USERNAME: "root",
                CONF_BOOTSTRAP_SSH_PASSWORD: "bad",
            }
        )
    )

    assert result["step_id"] == "bootstrap_install"
    assert result["errors"] == {"base": "ssh_auth_failed"}


def test_bootstrap_install_reports_verify_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    flow = BticinoC300XConfigFlow()
    flow.hass = SimpleNamespace()
    flow._setup_connection = {
        CONF_NAME: "Door",
        CONF_AGENT_HOST: "c300x.local",
        CONF_AGENT_PORT: 8091,
    }
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]
    flow.async_set_unique_id = (  # type: ignore[method-assign]
        lambda *_args, **_kwargs: asyncio.sleep(0)
    )
    flow._abort_if_unique_id_configured = lambda **_kwargs: None  # type: ignore[method-assign]

    async def install_agent(*_args: object, **_kwargs: object) -> None:
        return None

    async def ensure_installer_dependencies(_hass: object) -> None:
        return None

    async def probe_agent(*_args: object, **_kwargs: object) -> str:
        return "missing"

    monkeypatch.setattr(
        config_flow_module.secrets,
        "token_urlsafe",
        lambda length: f"token-{length}",
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow.async_ensure_installer_dependencies",
        ensure_installer_dependencies,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow.async_install_device_agent",
        install_agent,
    )
    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow._async_probe_agent",
        probe_agent,
    )

    result = asyncio.run(
        flow.async_step_bootstrap_install(
            {
                CONF_BOOTSTRAP_SSH_USERNAME: "root",
                CONF_BOOTSTRAP_SSH_PASSWORD: "temporary",
            }
        )
    )

    assert result["step_id"] == "bootstrap_install"
    assert result["errors"] == {"base": "device_install_verify_failed"}


def test_agent_auth_missing_connection_returns_user_form() -> None:
    flow = BticinoC300XConfigFlow()
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]

    result = asyncio.run(flow.async_step_agent_auth({CONF_AGENT_TOKEN: ""}))

    assert result["step_id"] == "user"


def test_agent_auth_requires_token_when_agent_challenged() -> None:
    flow = BticinoC300XConfigFlow()
    flow._setup_connection = {
        CONF_NAME: "Door",
        CONF_AGENT_HOST: "c300x.local",
        CONF_AGENT_PORT: 8091,
    }
    flow._setup_agent_needs_token = True
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]

    result = asyncio.run(flow.async_step_agent_auth({CONF_AGENT_TOKEN: ""}))

    assert result["step_id"] == "agent_auth"
    assert result["errors"] == {CONF_AGENT_TOKEN: "required"}


def test_user_features_without_connection_returns_user_form() -> None:
    flow = BticinoC300XConfigFlow()
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]

    result = asyncio.run(flow.async_step_user_features({}))

    assert result["step_id"] == "user"


def test_user_features_invalid_input_stays_on_features_form() -> None:
    flow = BticinoC300XConfigFlow()
    flow._setup_connection = {
        CONF_NAME: "Door",
        CONF_AGENT_HOST: "c300x.local",
        CONF_AGENT_PORT: 8091,
    }
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]

    result = asyncio.run(
        flow.async_step_user_features(
            {
                CONF_VIDEO_ENABLED: True,
                CONF_DOOR_AUDIO_LEVEL_DB: 42,
            }
        )
    )

    assert result["step_id"] == "user_features"
    assert result["errors"] == {CONF_DOOR_AUDIO_LEVEL_DB: "invalid_audio_level"}


def test_user_dashboard_without_features_returns_features_form() -> None:
    flow = BticinoC300XConfigFlow()
    flow._setup_connection = {
        CONF_NAME: "Door",
        CONF_AGENT_HOST: "c300x.local",
        CONF_AGENT_PORT: 8091,
    }
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]

    result = asyncio.run(flow.async_step_user_dashboard({}))

    assert result["step_id"] == "user_features"


def test_zeroconf_probes_agent_before_auth_form(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    flow = BticinoC300XConfigFlow()
    flow.hass = SimpleNamespace()
    flow.context = {}  # type: ignore[attr-defined]

    async def async_set_unique_id(unique_id: str, **_kwargs: object) -> None:
        calls.append(f"unique:{unique_id}")

    def abort_if_unique_id_configured(**_kwargs: object) -> None:
        calls.append("abort_check")

    async def probe_agent(_hass: object, connection: dict[str, object]) -> str:
        calls.append(f"probe:{connection[CONF_AGENT_HOST]}")
        return "auth_required"

    async def step_agent_auth() -> dict[str, object]:
        calls.append("agent_auth")
        return {
            "type": "form",
            "needs_token": flow._setup_agent_needs_token,
        }

    flow.async_set_unique_id = async_set_unique_id  # type: ignore[method-assign]
    flow._abort_if_unique_id_configured = abort_if_unique_id_configured  # type: ignore[method-assign]
    flow.async_step_agent_auth = step_agent_auth  # type: ignore[method-assign]
    flow._async_current_entries = lambda: []  # type: ignore[method-assign]
    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow._async_probe_agent",
        probe_agent,
    )

    result = asyncio.run(
        flow.async_step_zeroconf(
            SimpleNamespace(
                host="c300x-agent.local.",
                port=8091,
                properties={"serial": "ABCDEF", "name": "Door Station"},
                name="BTicino C300X Agent._bticino-c300x-agent._tcp.local.",
            )
        )
    )

    assert result == {"type": "form", "needs_token": True}
    assert calls == [
        "unique:abcdef",
        "abort_check",
        "probe:c300x-agent.local.",
        "agent_auth",
    ]


def test_zeroconf_preserves_stable_unique_id_at_entry_creation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def validated_identity(_hass, _connection):
        return {"device_id": "ABCDEF"}, {}

    monkeypatch.setattr(config_flow_module.config_flow_auth, "async_validate_connection", validated_identity)
    calls: list[str] = []
    flow = BticinoC300XConfigFlow()
    flow.hass = SimpleNamespace()
    flow.context = {}  # type: ignore[attr-defined]

    async def async_set_unique_id(unique_id: str, **_kwargs: object) -> None:
        calls.append(f"unique:{unique_id}")

    def abort_if_unique_id_configured(**_kwargs: object) -> None:
        calls.append("abort_check")

    async def probe_agent(_hass: object, connection: dict[str, object]) -> str:
        calls.append(f"probe:{connection[CONF_AGENT_HOST]}")
        return "reachable"

    async def step_agent_auth() -> dict[str, object]:
        calls.append("agent_auth")
        return {"type": "form"}

    def create_entry(**kwargs: object) -> dict[str, object]:
        calls.append("create_entry")
        return kwargs

    flow.async_set_unique_id = async_set_unique_id  # type: ignore[method-assign]
    flow._abort_if_unique_id_configured = abort_if_unique_id_configured  # type: ignore[method-assign]
    flow.async_step_agent_auth = step_agent_auth  # type: ignore[method-assign]
    flow.async_create_entry = create_entry  # type: ignore[method-assign]
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]
    flow._async_current_entries = lambda: []  # type: ignore[method-assign]
    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow._async_probe_agent",
        probe_agent,
    )

    asyncio.run(
        flow.async_step_zeroconf(
            SimpleNamespace(
                host="c300x-agent.local.",
                port=8091,
                properties={"serialno": "ABCDEF", "name": "Door Station"},
                name="BTicino C300X Agent._bticino-c300x-agent._tcp.local.",
            )
        )
    )
    snapshot_form = asyncio.run(
        flow.async_step_user_features(
            {
                CONF_DEVICE_UI_ENABLED: False,
                CONF_VIDEO_ENABLED: True,
            }
        )
    )
    # With video on, the visitor image settings follow as a step of their own.
    assert snapshot_form["step_id"] == "user_visitor_snapshot"
    activation_form = asyncio.run(
        flow.async_step_user_visitor_snapshot(snapshot_form["data_schema"]({}))
    )
    feature_form = asyncio.run(
        flow.async_step_user_device_activations(
            {CONF_DEVICE_ACTIVATION_FLOW_ACTION: DEVICE_ACTIVATION_FLOW_ACTION_DONE}
        )
    )
    result = asyncio.run(
        flow.async_step_user_dashboard({CONF_DEVICE_UI_ENABLED: False})
    )

    assert activation_form["step_id"] == "user_device_activations"
    assert feature_form["step_id"] == "user_dashboard_alarm"
    assert result["title"] == "Door Station"
    assert calls == [
        "unique:abcdef",
        "abort_check",
        "probe:c300x-agent.local.",
        "agent_auth",
        "unique:abcdef",
        "abort_check",
        "create_entry",
    ]


@pytest.mark.parametrize("host,port,merge", [
    ("192.0.2.60", 8091, True),
    ("192.0.2.99", 8091, False),
    ("192.0.2.60", 8092, False),
    ("c300x-agent.local.", 8091, False),
])
def test_zeroconf_only_merges_the_known_endpoint_without_disclosing_token(
    monkeypatch: pytest.MonkeyPatch,
    host: str,
    port: int,
    merge: bool,
) -> None:
    calls: list[str] = []
    entry = SimpleNamespace(
        unique_id="bticino_c300x:192.0.2.60:8091",
        data={
            CONF_AGENT_HOST: "192.0.2.60",
            CONF_AGENT_PORT: 8091,
            CONF_AGENT_TOKEN: "known-token",
        },
        options={},
    )
    flow = BticinoC300XConfigFlow()
    flow.context = {}  # type: ignore[attr-defined]
    flow.hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_update_entry=lambda target, **kwargs: calls.append(
                f"update:{target.unique_id}:{kwargs['unique_id']}"
            )
        )
    )

    async def async_set_unique_id(unique_id: str, **_kwargs: object) -> None:
        calls.append(f"unique:{unique_id}")

    def abort_if_unique_id_configured(**_kwargs: object) -> None:
        calls.append("abort_check")

    def async_abort(**kwargs: object) -> dict[str, object]:
        calls.append(f"abort:{kwargs['reason']}")
        return {"type": "abort", **kwargs}

    async def probe_agent(
        _hass: object,
        connection: dict[str, object],
        *,
        api_token: str = "",
    ) -> str:
        assert api_token == "", "Discovery must never disclose saved credentials"
        calls.append(f"probe:{connection[CONF_AGENT_HOST]}:{api_token}")
        return "missing"

    flow.async_set_unique_id = async_set_unique_id  # type: ignore[method-assign]
    flow._abort_if_unique_id_configured = abort_if_unique_id_configured  # type: ignore[method-assign]
    flow.async_abort = async_abort  # type: ignore[method-assign]
    flow._async_current_entries = lambda: [entry]  # type: ignore[method-assign]
    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow._async_probe_agent",
        probe_agent,
    )

    async def read_saved_endpoint(_hass, connection, *, api_token):
        assert connection[CONF_AGENT_HOST] == "192.0.2.60"
        assert api_token == "known-token"
        return {"device_id": "c300x-aabbcc001122"}

    monkeypatch.setattr(config_flow_module, "_async_agent_setup_data", read_saved_endpoint)

    result = asyncio.run(
        flow.async_step_zeroconf(
            SimpleNamespace(
                host=host,
                port=port,
                properties={"id": "c300x-aabbcc001122", "name": "Door Station"},
                name="BTicino C300X Agent._bticino-c300x-agent._tcp.local.",
            )
        )
    )

    assert result == {"type": "abort", "reason": "already_configured" if merge else "cannot_connect"}
    assert calls == [
        "unique:c300xaabbcc001122",
        "abort_check",
        *([
            "update:bticino_c300x:192.0.2.60:8091:c300xaabbcc001122",
            "abort:already_configured",
        ] if merge else [f"probe:{host}:", "abort:cannot_connect"]),
    ]


def test_zeroconf_rediscovery_requests_runtime_event_registration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    entry = SimpleNamespace(
        unique_id="c300xaabbcc001122",
        data={
            CONF_AGENT_HOST: "c300x-agent.local",
            CONF_AGENT_PORT: 8091,
        },
        options={},
        runtime_data=SimpleNamespace(),
    )
    flow = BticinoC300XConfigFlow()
    flow.hass = SimpleNamespace()
    flow._async_current_entries = lambda: [entry]  # type: ignore[method-assign]

    def request_registration(hass: object, target: object) -> bool:
        assert hass is flow.hass
        assert target is entry
        calls.append("register")
        return True

    monkeypatch.setattr(
        "custom_components.bticino_c300x.events.async_request_agent_event_registration",
        request_registration,
    )

    flow._async_request_existing_entry_event_registration(
        "C300X-AA-BB-CC-00-11-22",
        {
            CONF_AGENT_HOST: "c300x-agent.local.",
            CONF_AGENT_PORT: 8091,
        },
        discovery_matches_entry=lambda left, right: (
            str(left).replace("-", "").lower() == str(right).replace("-", "").lower()
        ),
    )

    assert calls == ["register"]


def test_installer_adopts_agent_mdns_id_and_aborts_parallel_discovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def validated_identity(_hass, _connection):
        return {"device_id": "c300xaabbcc001122"}, {}

    monkeypatch.setattr(config_flow_module.config_flow_auth, "async_validate_connection", validated_identity)
    calls: list[str] = []
    pending_flows = [{"flow_id": "zeroconf-flow"}]
    flow = BticinoC300XConfigFlow()
    flow.context = {}  # type: ignore[attr-defined]
    flow._setup_connection = {
        CONF_NAME: "BTicino C300X",
        CONF_AGENT_HOST: "c300x.local",
        CONF_AGENT_PORT: 8091,
        CONF_AGENT_TOKEN: "known-token",
    }
    flow.hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            flow=SimpleNamespace(
                async_abort=lambda flow_id: (
                    calls.append(f"abort_flow:{flow_id}"),
                    pending_flows.clear(),
                )
            )
        )
    )

    async def agent_stable_unique_id(
        _hass: object,
        connection: dict[str, object],
        *,
        api_token: str = "",
        setup_data_target: dict[str, object] | None = None,
    ) -> str:
        calls.append(f"agent_id:{connection[CONF_AGENT_HOST]}:{api_token}")
        return "c300xaabbcc001122"

    async def async_set_unique_id(unique_id: str, **kwargs: object) -> None:
        calls.append(f"unique:{unique_id}:{kwargs.get('raise_on_progress')}")

    def abort_if_unique_id_configured(**_kwargs: object) -> None:
        calls.append("abort_check")

    def create_entry(**kwargs: object) -> dict[str, object]:
        calls.append("create_entry")
        return kwargs

    flow._async_in_progress = (  # type: ignore[method-assign]
        lambda **_kwargs: list(pending_flows)
    )
    flow.async_set_unique_id = async_set_unique_id  # type: ignore[method-assign]
    flow._abort_if_unique_id_configured = abort_if_unique_id_configured  # type: ignore[method-assign]
    flow.async_create_entry = create_entry  # type: ignore[method-assign]
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]
    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow._async_agent_stable_unique_id",
        agent_stable_unique_id,
    )

    asyncio.run(flow._async_adopt_agent_unique_id(api_token="known-token"))
    snapshot_form = asyncio.run(
        flow.async_step_user_features(
            {
                CONF_DEVICE_UI_ENABLED: False,
                CONF_VIDEO_ENABLED: True,
            }
        )
    )
    # With video on, the visitor image settings follow as a step of their own.
    assert snapshot_form["step_id"] == "user_visitor_snapshot"
    activation_form = asyncio.run(
        flow.async_step_user_visitor_snapshot(snapshot_form["data_schema"]({}))
    )
    feature_form = asyncio.run(
        flow.async_step_user_device_activations(
            {CONF_DEVICE_ACTIVATION_FLOW_ACTION: DEVICE_ACTIVATION_FLOW_ACTION_DONE}
        )
    )
    result = asyncio.run(
        flow.async_step_user_dashboard({CONF_DEVICE_UI_ENABLED: False})
    )

    assert activation_form["step_id"] == "user_device_activations"
    assert feature_form["step_id"] == "user_dashboard_alarm"
    assert result["title"] == "BTicino C300X"
    assert calls == [
        "agent_id:c300x.local:known-token",
        "abort_flow:zeroconf-flow",
        "unique:c300xaabbcc001122:False",
        "abort_check",
        "create_entry",
    ]


def test_feature_schemas_keep_gui_patch_on_dashboard_page() -> None:
    setup_schema = _setup_features_schema(
        True,
    )
    reconfigure_schema = _reconfigure_features_schema(
        True,
    )

    assert _schema_key_names(setup_schema)[0] == CONF_VIDEO_ENABLED
    assert CONF_DEVICE_UI_ENABLED not in _schema_key_names(setup_schema)
    assert CONF_ALARM_ENTITY_ID not in _schema_key_names(setup_schema)
    assert CONF_WEATHER_ENTITY_ID not in _schema_key_names(setup_schema)
    assert CONF_DASHBOARD_ENTITIES not in _schema_key_names(setup_schema)
    assert _schema_key_names(reconfigure_schema)[0] == CONF_VIDEO_ENABLED
    assert CONF_DEVICE_UI_ENABLED not in _schema_key_names(reconfigure_schema)
    assert CONF_ALARM_ENTITY_ID not in _schema_key_names(reconfigure_schema)
    assert CONF_WEATHER_ENTITY_ID not in _schema_key_names(reconfigure_schema)
    assert CONF_DASHBOARD_ENTITIES not in _schema_key_names(reconfigure_schema)

    dashboard_schema = _dashboard_schema(default_device_ui_enabled=True)

    assert _schema_key_names(dashboard_schema) == [
        CONF_DEVICE_UI_ENABLED,
        CONF_DASHBOARD_PREVENT_RETURN,
        "dashboard_navigation",
        CONF_DASHBOARD_DYNAMIC_HOMEPAGE,
        CONF_ACTIONS_JSON,
    ]
    # Alarmo and the weather are set with the pages.
    assert CONF_ALARM_ENTITY_ID not in _schema_key_names(dashboard_schema)
    assert CONF_ALARM_PAGE_ENTITY_ID not in _schema_key_names(dashboard_schema)
    assert CONF_WEATHER_ENTITY_ID not in _schema_key_names(dashboard_schema)
    assert CONF_DASHBOARD_ENTITIES not in _schema_key_names(dashboard_schema)
    assert CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES not in _schema_key_names(
        dashboard_schema
    )
    assert CONF_VIDEO_PORT not in _schema_key_names(dashboard_schema)
    assert CONF_VIDEO_STREAM_PATH not in _schema_key_names(dashboard_schema)


def test_options_connection_schema_keeps_connection_on_first_page() -> None:
    entry = SimpleNamespace(
        data={
            CONF_AGENT_HOST: "old-agent.local",
            CONF_AGENT_PORT: 8091,
            CONF_AGENT_TOKEN: "agent-token",
            CONF_CALLBACK_BASE_URL: "http://192.0.2.10:8123",
        },
        options={
            CONF_AGENT_HOST: "agent.local",
            CONF_AGENT_PORT: 8092,
            CONF_MAINTENANCE_TOKEN: "maintenance-token",
            CONF_CALLBACK_BASE_URL: "http://192.0.2.11:8123",
        },
    )

    result = _options_connection_schema(entry)(
        {
            CONF_AGENT_HOST: "agent.local",
            CONF_AGENT_PORT: 8092,
            CONF_AGENT_TOKEN: "agent-token",
            CONF_MAINTENANCE_TOKEN: "maintenance-token",
            CONF_CALLBACK_BASE_URL: "http://192.0.2.11:8123",
        }
    )

    assert result[CONF_AGENT_HOST] == "agent.local"
    assert result[CONF_MAINTENANCE_TOKEN] == "maintenance-token"
    assert result[CONF_CALLBACK_BASE_URL] == "http://192.0.2.11:8123"
    assert _current_connection_options(entry)[CONF_CALLBACK_BASE_URL] == (
        "http://192.0.2.11:8123"
    )


def test_reconfigure_schema_uses_effective_option_overrides() -> None:
    entry = SimpleNamespace(
        data={
            CONF_AGENT_HOST: "old-agent.local",
            CONF_AGENT_PORT: 8091,
            CONF_AGENT_TOKEN: "old-token",
            CONF_MAINTENANCE_TOKEN: "old-maintenance",
            CONF_CALLBACK_BASE_URL: "http://192.0.2.10:8123",
            CONF_ALARM_ENTITY_ID: "alarm_control_panel.old",
            CONF_ALARM_PAGE_ENTITY_ID: "switch.old",
            CONF_WEATHER_ENTITY_ID: "weather.old",
            CONF_DASHBOARD_ENTITIES: ["switch.old"],
            CONF_VIDEO_ENABLED: False,
            CONF_VIDEO_PORT: 6554,
            CONF_VIDEO_STREAM_PATH: "/doorbell-video",
            CONF_DEVICE_UI_ENABLED: False,
        },
        options={
            CONF_AGENT_HOST: "agent.local",
            CONF_AGENT_PORT: 8092,
            CONF_AGENT_TOKEN: "option-token",
            CONF_MAINTENANCE_TOKEN: "",
            CONF_CALLBACK_BASE_URL: "http://192.0.2.11:8123",
            CONF_ALARM_ENTITY_ID: "alarm_control_panel.home",
            CONF_ALARM_PAGE_ENTITY_ID: "button.stair_light",
            CONF_WEATHER_ENTITY_ID: "weather.home",
            CONF_DASHBOARD_ENTITIES: ["switch.entry"],
            CONF_VIDEO_ENABLED: True,
            CONF_CREATE_HOMEASSISTANT_USER: False,
            CONF_DOOR_AUDIO_LEVEL_DB: 9,
            CONF_AUDIO_FINE_GAIN_DB: 4,
            CONF_VIDEO_PORT: 6555,
            CONF_VIDEO_STREAM_PATH: "/custom-video",
            CONF_DEVICE_UI_ENABLED: True,
            CONF_ACTIONS: {
                "standby": {"domain": "button", "service": "press"},
            },
            CONF_DASHBOARD_PREVENT_RETURN: False,
            CONF_DEVICE_ACTIVATION_MODE: DEVICE_ACTIVATION_MODE_MANUAL,
        },
    )

    connection_schema = _reconfigure_connection_schema_from_current(entry)
    connection = connection_schema({})
    connection_with_callback = connection_schema(
        {CONF_CALLBACK_BASE_URL: "http://192.0.2.11:8123"}
    )
    features = _reconfigure_features_schema_from_current(entry)({})

    assert connection[CONF_AGENT_HOST] == "agent.local"
    assert connection[CONF_AGENT_PORT] == 8092
    assert connection[CONF_AGENT_TOKEN] == ""
    assert connection[CONF_MAINTENANCE_TOKEN] == ""
    assert connection_with_callback[CONF_CALLBACK_BASE_URL] == (
        "http://192.0.2.11:8123"
    )
    assert CONF_ALARM_ENTITY_ID not in features
    assert CONF_WEATHER_ENTITY_ID not in features
    assert features[CONF_VIDEO_ENABLED] is True
    assert features[CONF_CREATE_HOMEASSISTANT_USER] is False
    assert features[CONF_DOOR_AUDIO_LEVEL_DB] == "9"
    assert features[CONF_AUDIO_FINE_GAIN_DB] == 4
    assert CONF_VIDEO_PORT not in features
    assert CONF_VIDEO_STREAM_PATH not in features
    assert CONF_DEVICE_UI_ENABLED not in features
    assert CONF_DASHBOARD_PREVENT_RETURN not in features
    assert CONF_DEVICE_ACTIVATION_MODE not in features
    assert CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P not in features
    assert CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N not in features
    assert _current_feature_options(entry)[CONF_ALARM_ENTITY_ID] == "alarm_control_panel.home"
    assert _current_feature_options(entry)[CONF_ALARM_PAGE_ENTITY_ID] == "button.stair_light"
    assert _current_feature_options(entry)[CONF_WEATHER_ENTITY_ID] == "weather.home"
    assert _current_feature_options(entry)[CONF_DASHBOARD_ENTITIES] == ["switch.entry"]
    assert _current_feature_options(entry)[CONF_VIDEO_PORT] == 6555
    assert _current_feature_options(entry)[CONF_VIDEO_STREAM_PATH] == "/custom-video"
    assert _current_feature_options(entry)[CONF_DEVICE_UI_ENABLED] is True
    assert _current_feature_options(entry)[CONF_CREATE_HOMEASSISTANT_USER] is False
    assert _current_feature_options(entry)[CONF_DOOR_AUDIO_LEVEL_DB] == 9
    assert _current_feature_options(entry)[CONF_AUDIO_FINE_GAIN_DB] == 4
    assert _current_feature_options(entry)[CONF_ACTIONS] == {
        "standby": {"domain": "button", "service": "press"}
    }
    assert _current_feature_options(entry)[CONF_DASHBOARD_PREVENT_RETURN] is False


def test_reconfigure_hidden_gui_fields_keep_existing_actions() -> None:
    defaults = {
        CONF_ALARM_ENTITY_ID: "alarm_control_panel.home",
        CONF_WEATHER_ENTITY_ID: "weather.home",
        CONF_DASHBOARD_ENTITIES: ["switch.entry"],
        CONF_ACTIONS: {
            "scene:leave": {
                "data": {},
                "domain": "scene",
                "service": "turn_on",
                "target": {"entity_id": "scene.leave_home"},
            }
        },
        CONF_DASHBOARD_PREVENT_RETURN: False,
        CONF_VIDEO_PORT: 6555,
        CONF_VIDEO_STREAM_PATH: "/custom-video",
        CONF_DOOR_AUDIO_LEVEL_DB: 3,
        CONF_AUDIO_FINE_GAIN_DB: 5,
    }

    prepared = _feature_input_defaults(
        {
            CONF_DEVICE_UI_ENABLED: True,
            CONF_VIDEO_ENABLED: True,
            CONF_CREATE_HOMEASSISTANT_USER: True,
        },
        defaults,
    )
    feature_data, errors = _feature_input(prepared)

    assert errors == {}
    assert feature_data[CONF_ALARM_ENTITY_ID] == "alarm_control_panel.home"
    assert feature_data[CONF_WEATHER_ENTITY_ID] == "weather.home"
    assert feature_data[CONF_DASHBOARD_ENTITIES] == ["switch.entry"]
    assert feature_data[CONF_VIDEO_PORT] == 6555
    assert feature_data[CONF_VIDEO_STREAM_PATH] == "/custom-video"
    assert feature_data[CONF_DOOR_AUDIO_LEVEL_DB] == 3
    assert feature_data[CONF_AUDIO_FINE_GAIN_DB] == 5
    assert feature_data[CONF_ACTIONS] == defaults[CONF_ACTIONS]
    assert feature_data[CONF_DASHBOARD_PREVENT_RETURN] is False


def test_options_features_schema_excludes_dashboard_fields() -> None:
    entry = SimpleNamespace(
        data={
            CONF_ALARM_ENTITY_ID: "alarm_control_panel.home",
            CONF_WEATHER_ENTITY_ID: "weather.home",
            CONF_DASHBOARD_ENTITIES: ["sensor.temperature"],
        },
        options={
            CONF_VIDEO_ENABLED: True,
            CONF_CREATE_HOMEASSISTANT_USER: True,
            CONF_ACTIONS: {"standby": {"domain": "button", "service": "press"}},
            CONF_DEVICE_UI_ENABLED: True,
            CONF_DASHBOARD_PREVENT_RETURN: False,
        },
    )

    result = _options_features_schema(entry)(
        {
            CONF_VIDEO_ENABLED: True,
        }
    )

    assert result[CONF_VIDEO_ENABLED] is True
    assert result[CONF_CREATE_HOMEASSISTANT_USER] is True
    assert result[CONF_DOOR_AUDIO_LEVEL_DB] == str(DEFAULT_DOOR_AUDIO_LEVEL_DB)
    assert result[CONF_AUDIO_FINE_GAIN_DB] == DEFAULT_AUDIO_FINE_GAIN_DB
    assert CONF_DEVICE_UI_ENABLED not in result
    assert CONF_DASHBOARD_PREVENT_RETURN not in result
    assert CONF_ACTIONS_JSON not in result


def test_dashboard_schema_keeps_dashboard_fields_on_own_page() -> None:
    schema = _dashboard_schema(
        _actions_json({"standby": {"domain": "button", "service": "press"}}),
        default_device_ui_enabled=True,
    )

    result = schema(
        {
            CONF_ACTIONS_JSON: '{"standby":{"domain":"button","service":"press"}}',
        }
    )

    assert CONF_ALARM_ENTITY_ID not in result
    assert CONF_WEATHER_ENTITY_ID not in result
    assert CONF_DASHBOARD_ENTITIES not in result
    assert result[CONF_ACTIONS_JSON] == '{"standby":{"domain":"button","service":"press"}}'
    assert result[CONF_DEVICE_UI_ENABLED] is True
    assert result[CONF_DASHBOARD_PREVENT_RETURN] is False


def test_dashboard_schema_orders_checkbox_options_first() -> None:
    schema = _dashboard_schema()

    keys = [getattr(key, "schema", key) for key in schema.schema]

    assert keys[:2] == [
        CONF_DEVICE_UI_ENABLED,
        CONF_DASHBOARD_PREVENT_RETURN,
    ]


def test_dashboard_schema_keeps_entity_display_controls_on_separate_page() -> None:
    schema = _dashboard_schema()

    result = schema({})

    assert "1. Temperature - Name" not in result
    assert "1. Temperature - Custom name" not in result
    assert "1. Temperature - Secondary line" not in result


def test_dashboard_entity_display_schema_adds_controls_for_selected_entities() -> None:
    schema = _dashboard_entity_display_schema(
        default_dashboard_entities=["sensor.temperature"],
        default_dashboard_entity_display_overrides={
            "sensor.temperature": {
                "name": "custom",
                "custom_name": "Outside",
                "secondary": "none",
            }
        },
    )

    result = schema({})
    custom_name = next(key for key in schema.schema if key == "1. Temperature - Custom name")

    assert result["1. Temperature - Name"] == "custom"
    # A suggested value prefills the field and still lets the user empty it.
    assert "1. Temperature - Custom name" not in result
    assert custom_name.description == {"suggested_value": "Outside"}
    assert result["1. Temperature - Secondary line"] == "none"


def test_options_features_schema_never_contains_dashboard_fields() -> None:
    entry = SimpleNamespace(
        data={
            CONF_ALARM_ENTITY_ID: "alarm_control_panel.home",
            CONF_WEATHER_ENTITY_ID: "weather.home",
            CONF_DASHBOARD_ENTITIES: ["switch.entry"],
        },
        options={
            CONF_VIDEO_ENABLED: True,
            CONF_ACTIONS: {"standby": {"domain": "button", "service": "press"}},
            CONF_DEVICE_UI_ENABLED: False,
            CONF_DASHBOARD_PREVENT_RETURN: False,
        },
    )

    disabled_keys = _schema_key_names(_options_features_schema(entry))
    enabled_keys = _schema_key_names(
        _options_features_schema(entry, video_enabled=True)
    )

    assert disabled_keys[0] == CONF_VIDEO_ENABLED
    assert CONF_DEVICE_UI_ENABLED not in disabled_keys
    assert CONF_ALARM_ENTITY_ID not in disabled_keys
    assert CONF_WEATHER_ENTITY_ID not in disabled_keys
    assert CONF_DASHBOARD_ENTITIES not in disabled_keys
    assert CONF_ACTIONS_JSON not in disabled_keys
    assert CONF_DASHBOARD_PREVENT_RETURN not in disabled_keys
    expected = [
        CONF_VIDEO_ENABLED,
        CONF_CREATE_HOMEASSISTANT_USER,
        CONF_DOOR_AUDIO_LEVEL_DB,
        CONF_AUDIO_FINE_GAIN_DB,
    ]
    if config_schemas.HA_SUPPORTS_NATIVE_CAMERA_TWO_WAY_AUDIO:
        expected.insert(1, CONF_NATIVE_TWO_WAY_AUDIO)
    assert enabled_keys[:len(expected)] == expected
    assert CONF_DEVICE_ACTIVATION_MODE not in enabled_keys
    assert CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P not in enabled_keys
    assert CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N not in enabled_keys
    assert CONF_DEVICE_UI_ENABLED not in enabled_keys
    assert CONF_ALARM_ENTITY_ID not in enabled_keys
    assert CONF_WEATHER_ENTITY_ID not in enabled_keys
    assert CONF_DASHBOARD_ENTITIES not in enabled_keys
    assert CONF_ACTIONS_JSON not in enabled_keys
    assert CONF_DASHBOARD_PREVENT_RETURN not in enabled_keys


def test_reconfigure_clears_stale_option_overrides() -> None:
    updates: list[dict[str, object]] = []

    class _FakeConfigEntries:
        def async_update_entry(self, entry: object, *, options: dict[str, object]) -> None:
            updates.append(options)

    hass = SimpleNamespace(config_entries=_FakeConfigEntries())
    entry = SimpleNamespace(
        options={
            CONF_AGENT_HOST: "old-option.local",
            CONF_VIDEO_ENABLED: False,
            CONF_DASHBOARD_PREVENT_RETURN: False,
            "unrelated": "keep",
        }
    )

    _clear_reconfigured_option_overrides(
        hass,
        entry,
        {
            CONF_AGENT_HOST: "new-data.local",
            CONF_VIDEO_ENABLED: True,
        },
    )

    assert updates == [
        {
            CONF_DASHBOARD_PREVENT_RETURN: False,
            "unrelated": "keep",
        }
    ]


def test_reconfigure_clears_stale_webrtc_ice_policy_option_override() -> None:
    updates: list[dict[str, object]] = []

    class _FakeConfigEntries:
        def async_update_entry(self, entry: object, *, options: dict[str, object]) -> None:
            updates.append(options)

    hass = SimpleNamespace(config_entries=_FakeConfigEntries())
    entry = SimpleNamespace(options={CONF_WEBRTC_ICE_POLICY: "all", "unrelated": "keep"})

    _clear_reconfigured_option_overrides(
        hass, entry, {CONF_WEBRTC_ICE_POLICY: "prefer_ipv4_ula"}
    )

    # The stale options override must be cleared so the reconfigured data value
    # is not shadowed by the old options value (options win over data).
    assert updates == [{"unrelated": "keep"}]


def test_reconfigure_preserves_existing_unique_id() -> None:
    assert _reconfigure_unique_id(SimpleNamespace(unique_id="c300x-serial")) == "c300x-serial"
    assert _reconfigure_unique_id(SimpleNamespace(unique_id=None)) == "bticino_c300x"


def test_dashboard_schema_defaults_keep_page_open_disabled() -> None:
    result = _dashboard_schema()({})

    assert result[CONF_DASHBOARD_PREVENT_RETURN] is False


def test_dashboard_input_defaults_preserve_existing_keep_page_open() -> None:
    defaults = {
        CONF_ALARM_ENTITY_ID: "",
        CONF_ALARM_PAGE_ENTITY_ID: "button.stair_light",
        CONF_WEATHER_ENTITY_ID: "",
        CONF_DASHBOARD_ENTITIES: [],
        CONF_ACTIONS: {},
        CONF_DASHBOARD_PREVENT_RETURN: True,
    }

    result = _dashboard_input_defaults({}, defaults)

    assert result[CONF_DASHBOARD_PREVENT_RETURN] is True
    assert result[CONF_ALARM_PAGE_ENTITY_ID] == "button.stair_light"


def test_submitted_dashboard_clears_omitted_optional_fields():
    from custom_components.bticino_c300x.config_flow_alarm import alarm_input
    from custom_components.bticino_c300x.config_flow_dashboard import dashboard_form_input
    from custom_components.bticino_c300x.config_flow_dashboard_pages import dashboard_pages_input

    defaults = {
        CONF_ALARM_ENTITY_ID: "alarm_control_panel.home",
        CONF_ALARM_PAGE_ENTITY_ID: "button.stair_light",
        CONF_WEATHER_ENTITY_ID: "weather.home",
        CONF_DASHBOARD_ENTITIES: ["light.room"],
        CONF_ACTIONS: {"open": {"service": "button.press", "entity_id": "button.door"}},
        CONF_DASHBOARD_PREVENT_RETURN: True,
    }
    # Only fields shown in the submitted settings area are cleared.
    result = _dashboard_input_defaults(dashboard_form_input(_dashboard_schema()({})), defaults)
    assert result[CONF_ACTIONS_JSON] == ""
    assert result[CONF_ALARM_ENTITY_ID] == defaults[CONF_ALARM_ENTITY_ID]
    assert result[CONF_WEATHER_ENTITY_ID] == defaults[CONF_WEATHER_ENTITY_ID]
    assert result[CONF_DASHBOARD_ENTITIES] == defaults[CONF_DASHBOARD_ENTITIES]

    cleared_alarm, errors = alarm_input(defaults, {})
    assert errors == {}
    assert cleared_alarm[CONF_ALARM_ENTITY_ID] == ""
    assert cleared_alarm[CONF_ALARM_PAGE_ENTITY_ID] == ""
    assert cleared_alarm[CONF_WEATHER_ENTITY_ID] == defaults[CONF_WEATHER_ENTITY_ID]

    cleared_pages, errors = dashboard_pages_input(defaults, {"page_1": {}})
    assert errors == {}
    assert cleared_pages[CONF_WEATHER_ENTITY_ID] == ""
    assert cleared_pages[CONF_DASHBOARD_ENTITIES] == []
    assert cleared_pages[CONF_ALARM_ENTITY_ID] == defaults[CONF_ALARM_ENTITY_ID]


@pytest.mark.parametrize(
    ("status", "label"),
    [
        ({}, "unknown"),
        ({"available": False, "state": "patched", "patched": True}, "unavailable"),
        ({"available": True, "patched": True}, "patched"),
        ({"available": True, "patched": False}, "original"),
        ({"available": True, "state": "partial", "patched": None}, "partial"),
        ({"available": True, "state": "restore_needed"}, "restore_needed"),
        ({"available": True, "patched": True, "qt5_overlay": "active"}, "patched"),
        ({"available": True, "patched": True, "qt5_overlay": "failed"}, "display_failed"),
        ({"available": True, "patched": False, "qt5_overlay": "failed"}, "display_failed"),
        ({"available": True, "patched": True, "qt5_overlay": "incomplete"}, "partial"),
        ({"available": True, "patched": True, "qt5_overlay": "off"}, "partial"),
    ],
)
def test_qml_patch_status_label_is_concise(
    status: dict[str, object],
    label: str,
) -> None:
    assert _qml_patch_status_label(status) == label


def test_qml_patch_status_placeholder_refreshes_agent_once() -> None:
    api = _FakeQmlPatchApi(
        {"available": True, "patched": False, "state": "original"}
    )
    entry = SimpleNamespace(
        runtime_data=SimpleNamespace(
            api=api,
            qml_patch_status={},
            qml_patch_status_updated_at=None,
        )
    )

    placeholders = asyncio.run(_async_qml_patch_description_placeholders(entry))
    cached_placeholders = asyncio.run(_async_qml_patch_description_placeholders(entry))

    assert placeholders == {"qml_patch_status": "not applied (original files)"}
    assert cached_placeholders == {"qml_patch_status": "not applied (original files)"}
    assert api.calls == 1
    assert entry.runtime_data.qml_patch_status["state"] == "original"
    assert entry.runtime_data.qml_patch_status_updated_at is not None


def test_user_dashboard_form_passes_qml_patch_status_placeholder() -> None:
    flow = BticinoC300XConfigFlow()
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]

    flow.hass = None  # type: ignore[assignment]
    result = asyncio.run(flow._async_show_user_dashboard_form(None, {}))  # noqa: SLF001

    assert result["step_id"] == "user_dashboard"
    assert result["description_placeholders"] == {"qml_patch_status": "unknown"}


def test_qml_patch_status_flow_forms_pass_description_placeholders() -> None:
    repo_root = Path(__file__).resolve().parents[1]
    strings = json.loads(
        (repo_root / "custom_components/bticino_c300x/strings.json").read_text()
    )
    qml_patch_steps = {
        step_id
        for section in ("config", "options")
        for step_id, step in strings[section]["step"].items()
        if "{qml_patch_status}" in step.get("description", "")
    }
    source_path = repo_root / "custom_components/bticino_c300x/config_flow.py"
    tree = ast.parse(source_path.read_text(), filename=str(source_path))
    missing_placeholders: list[str] = []

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "async_show_form":
            continue

        step_id = None
        has_description_placeholders = False
        for keyword in node.keywords:
            if keyword.arg == "description_placeholders":
                has_description_placeholders = True
            if (
                keyword.arg == "step_id"
                and isinstance(keyword.value, ast.Constant)
                and isinstance(keyword.value.value, str)
            ):
                step_id = keyword.value.value

        if step_id in qml_patch_steps and not has_description_placeholders:
            missing_placeholders.append(f"{step_id}:{node.lineno}")

    assert missing_placeholders == []


def _options_flow(entry):
    """Return an options flow that saves into the given entry."""

    def update_entry(target, *, options=None, data=None):
        if data is not None:
            target.data = dict(data)
        if options is None:
            return False
        changed = target.options != options
        target.options = dict(options)
        return changed

    entry.update_listeners = [object()]
    flow = BticinoC300XOptionsFlow(entry)
    flow.hass = SimpleNamespace(  # type: ignore[assignment]
        config_entries=SimpleNamespace(
            async_update_entry=update_entry, async_schedule_reload=lambda _entry_id: None
        ),
        # No Supervisor: nothing is read from add-ons.
        config=SimpleNamespace(components=set()),
    )
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]
    flow.async_create_entry = lambda **kwargs: {  # type: ignore[method-assign]
        "type": "create_entry",
        **kwargs,
    }
    return flow


def _set_manual_stair_light(flow, overview, p, n):
    first = asyncio.run(overview({"inventory_action": "stair_light"}))
    assert CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P not in first["data_schema"]({})
    manual = asyncio.run(flow.async_step_stair_light_settings({CONF_DEVICE_ACTIVATION_MODE: "manual"}))
    assert CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P in manual["data_schema"].schema
    with pytest.raises(config_schemas.vol.Invalid):
        manual["data_schema"]({})
    asyncio.run(flow.async_step_stair_light_settings({
        CONF_DEVICE_ACTIVATION_MODE: "manual",
        CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: p, CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: n,
    }))


def _options_area(entry, step_id, user_input=None):
    """Open one area of the options menu on a flow of its own."""

    flow = _options_flow(entry)
    return flow, asyncio.run(getattr(flow, f"async_step_{step_id}")(user_input))


def _save_options_area(entry, result) -> None:
    """Check that an area saved: the entry is updated and the menu is back."""

    assert (result["type"], result["step_id"]) == ("menu", "init"), result
    result["data"] = dict(entry.options)


def _options_menu_of(entry) -> list[str]:
    """Return the areas of the settings menu, the Display submenu unfolded."""

    menu = asyncio.run(BticinoC300XOptionsFlow(entry).async_step_init())
    assert (menu["type"], menu["step_id"]) == ("menu", "init")
    assert menu["menu_options"][-2:] == ["display", "done"]
    display = asyncio.run(BticinoC300XOptionsFlow(entry).async_step_display())
    assert (display["type"], display["step_id"]) == ("menu", "display")
    assert display["menu_options"][-1] == "init"
    return [*menu["menu_options"][:-2], *display["menu_options"][:-1]]


def test_options_flow_returns_to_the_menu_after_saving_and_done_closes_it() -> None:
    """Saving an area stores it at once and shows the menu again.

    So several areas can be changed without opening the dialog again. An
    area submitted as it is writes nothing, and Done hands back what is
    saved without changing it.
    """

    updates: list[dict] = []
    entry = SimpleNamespace(
        data={CONF_AGENT_HOST: "agent.local", CONF_AGENT_PORT: 8091, CONF_AGENT_TOKEN: "token"},
        options={},
        runtime_data=None,
    )
    flow = _options_flow(entry)
    save = flow.hass.config_entries.async_update_entry

    def counted(target, *, options):
        updates.append(dict(options))
        save(target, options=options)

    flow.hass.config_entries.async_update_entry = counted
    form = asyncio.run(flow.async_step_dashboard_alarm())
    assert form["step_id"] == "dashboard_alarm"
    menu = asyncio.run(flow.async_step_dashboard_alarm({CONF_ALARM_ENTITY_ID: "alarm_control_panel.home"}))
    assert (menu["type"], menu["step_id"]) == ("menu", "init")
    assert menu["menu_options"][-1] == "done"
    assert len(updates) == 1
    assert entry.options[CONF_ALARM_ENTITY_ID] == "alarm_control_panel.home"

    # The same flow opens the next area from what is saved now.
    asyncio.run(flow.async_step_dashboard_alarm())
    menu = asyncio.run(flow.async_step_dashboard_alarm({CONF_ALARM_ENTITY_ID: "alarm_control_panel.home"}))
    assert (menu["type"], menu["step_id"]) == ("menu", "init")
    assert len(updates) == 1

    done = asyncio.run(flow.async_step_done())
    assert done["type"] == "create_entry"
    assert done["data"] == entry.options
    assert len(updates) == 1


def test_options_flow_unchanged_submit_writes_nothing_on_an_entry_from_an_older_release() -> None:
    """Leaving an area unchanged does not reload an entry that lacks newer settings.

    An entry saved by an older release has no value for settings added since.
    Filling them with their defaults is not a change the user made, so it
    must not be written (a write reloads the entry and ends a running call).
    """

    updates: list[dict] = []
    entry = SimpleNamespace(
        data={CONF_AGENT_HOST: "agent.local", CONF_AGENT_PORT: 8091, CONF_AGENT_TOKEN: "token"},
        options={CONF_ALARM_ENTITY_ID: "alarm_control_panel.home"},
        runtime_data=None,
    )
    flow = _options_flow(entry)
    flow.hass.config_entries.async_update_entry = (
        lambda _target, *, options: updates.append(dict(options))
    )
    asyncio.run(flow.async_step_dashboard_alarm())
    menu = asyncio.run(flow.async_step_dashboard_alarm({CONF_ALARM_ENTITY_ID: "alarm_control_panel.home"}))
    assert (menu["type"], menu["step_id"]) == ("menu", "init")
    assert updates == []

    # A real change is still written, with every setting.
    asyncio.run(flow.async_step_dashboard_alarm())
    asyncio.run(flow.async_step_dashboard_alarm({CONF_ALARM_ENTITY_ID: "alarm_control_panel.other"}))
    assert len(updates) == 1
    assert updates[0][CONF_ALARM_ENTITY_ID] == "alarm_control_panel.other"
    assert updates[0][CONF_AGENT_HOST] == "agent.local"


def test_options_flow_saves_each_area_and_keeps_the_others() -> None:
    """The options menu leads to areas that each save on their own.

    An area writes all settings, so the ones it does not show have to come
    out as they were saved. After every area was saved once, the entry holds
    what each of them set.
    """

    entry = SimpleNamespace(
        data={
            CONF_AGENT_HOST: "old-agent.local",
            CONF_AGENT_PORT: 8091,
            CONF_AGENT_TOKEN: "old-token",
            CONF_MAINTENANCE_TOKEN: "",
            CONF_CALLBACK_BASE_URL: "",
            CONF_VIDEO_ENABLED: False,
            CONF_CREATE_HOMEASSISTANT_USER: False,
            CONF_DEVICE_ACTIVATION_MODE: DEVICE_ACTIVATION_MODE_AUTO,
            CONF_ALARM_ENTITY_ID: "",
            CONF_ALARM_PAGE_ENTITY_ID: "",
            CONF_WEATHER_ENTITY_ID: "",
            CONF_DASHBOARD_ENTITIES: [],
            CONF_ACTIONS: {},
            CONF_DASHBOARD_PREVENT_RETURN: False,
            CONF_VIDEO_PORT: 6554,
            CONF_VIDEO_STREAM_PATH: DEFAULT_VIDEO_STREAM_PATH,
            CONF_DEVICE_UI_ENABLED: False,
        },
        options={},
        runtime_data=None,
        entry_id="entry-areas",
    )
    # Without the Display patch there are no pages or tiles to set up.
    assert _options_menu_of(entry) == [
        "connection", "video_audio", "device_activations", "dashboard", "dashboard_alarm",
    ]

    _flow, result = _options_area(entry, "connection", {
        CONF_AGENT_HOST: "agent.local",
        CONF_AGENT_PORT: 8092,
        CONF_AGENT_TOKEN: "agent-token",
        CONF_MAINTENANCE_TOKEN: "maintenance-token",
        CONF_CALLBACK_BASE_URL: "http://192.0.2.10:8123",
    })
    _save_options_area(entry, result)

    _flow, result = _options_area(entry, "features", {
        CONF_VIDEO_ENABLED: True,
        CONF_CREATE_HOMEASSISTANT_USER: False,
        CONF_AUDIO_FINE_GAIN_DB: 2,
    })
    _save_options_area(entry, result)

    # The activations are edited over several forms of one flow.
    flow, _ = _options_area(entry, "device_activations")
    _set_manual_stair_light(flow, flow.async_step_device_activations, "02", "01")
    asyncio.run(flow.async_step_device_activations({"inventory_action": "manual"}))
    activation_item_form = asyncio.run(flow.async_step_manual_functions({
        CONF_DEVICE_ACTIVATION_FLOW_ACTION: DEVICE_ACTIVATION_FLOW_ACTION_ADD,
    }))
    assert activation_item_form["step_id"] == "manual_function"
    activation_manage_form = asyncio.run(
        flow.async_step_manual_function(
            {
                CONF_DEVICE_ACTIVATION_ITEM_ID: "front_lock",
                CONF_DEVICE_ACTIVATION_ITEM_NAME: "Front lock",
                CONF_DEVICE_ACTIVATION_ITEM_TYPE: "lock",
                CONF_DEVICE_ACTIVATION_ITEM_ADDRESS: "10",
            }
        )
    )
    assert activation_manage_form["step_id"] == "manual_functions"
    asyncio.run(flow.async_step_manual_functions({CONF_DEVICE_ACTIVATION_FLOW_ACTION: "done"}))
    _save_options_area(entry, asyncio.run(
        flow.async_step_device_activations(
            {CONF_DEVICE_ACTIVATION_FLOW_ACTION: DEVICE_ACTIVATION_FLOW_ACTION_DONE}
        )
    ))

    _flow, result = _options_area(entry, "dashboard", {
        CONF_DEVICE_UI_ENABLED: True,
        CONF_ACTIONS_JSON: '{"standby":{"domain":"button","service":"press"}}',
        CONF_DASHBOARD_PREVENT_RETURN: True,
    })
    _save_options_area(entry, result)
    # The patch is on: pages can be set up, and there are no tiles yet.
    assert _options_menu_of(entry) == [
        "connection", "video_audio", "device_activations",
        "dashboard", "dashboard_page_list", "dashboard_alarm",
    ]

    # Video is on now, so the visitor image has an area of its own. It starts
    # from the stream's size, a three second delay and the date in the image.
    _flow, snapshot_form = _options_area(entry, "visitor_snapshot")
    assert snapshot_form["step_id"] == "visitor_snapshot"
    assert snapshot_form["data_schema"]({}) == {
        "snapshot_width": 800,
        "snapshot_height": 480,
        "snapshot_delay_seconds": 3,
        "snapshot_retention_days": 14,
        "snapshot_timestamp": True,
    }
    snapshot_settings = {
        "snapshot_width": 400,
        "snapshot_height": 288,
        "snapshot_delay_seconds": 2,
        "snapshot_retention_days": 30,
        "snapshot_timestamp": False,
    }
    # A size the display cannot deliver is refused on its own field.
    _flow, refused = _options_area(
        entry, "visitor_snapshot", {**snapshot_settings, "snapshot_width": 801}
    )
    assert refused["step_id"] == "visitor_snapshot"
    assert refused["errors"] == {"snapshot_width": "invalid_snapshot_option"}
    # The form comes back with what was typed, not with the saved values.
    typed = {str(key): key.default() for key in refused["data_schema"].schema}
    assert typed == {**snapshot_settings, "snapshot_width": 801}
    _flow, result = _options_area(entry, "visitor_snapshot", snapshot_settings)
    _save_options_area(entry, result)
    assert {key: entry.options[key] for key in snapshot_settings} == snapshot_settings

    # The weather is set with the status page.
    _flow, result = _options_area(entry, "dashboard_pages", {
        "page_1": {"weather_entity_id": "weather.home"},
        "page_2": {"name": "Doors", "position": 5, "entities": ["switch.entry"]},
    })
    _save_options_area(entry, result)

    # Alarmo and its quick action have an area of their own.
    _flow, result = _options_area(entry, "dashboard_alarm", {
        "alarm_entity_id": "alarm_control_panel.home",
        "alarm_page_entity_id": "button.stair_light",
    })
    _save_options_area(entry, result)
    assert _options_menu_of(entry) == [
        "connection", "video_audio", "device_activations",
        "dashboard", "dashboard_page_list", "dashboard_entity_display", "dashboard_alarm",
    ]
    # The areas saved since then left the visitor image settings alone.
    assert {key: entry.options[key] for key in snapshot_settings} == snapshot_settings

    flow, entity_options_form = _options_area(entry, "dashboard_entity_display")
    assert entity_options_form["step_id"] == "dashboard_entity_display"
    result = asyncio.run(
        flow.async_step_dashboard_entity_display(
            entity_options_form["data_schema"]({
                "Doors \u203a Entry": {"Name": "Entry", "Secondary line": "state"},
                "Alarm page \u203a Stair Light": {},
            })
        )
    )
    _save_options_area(entry, result)

    assert result["data"][CONF_AGENT_HOST] == "agent.local"
    assert result["data"][CONF_AGENT_PORT] == 8092
    assert result["data"][CONF_AGENT_TOKEN] == "agent-token"
    assert result["data"][CONF_MAINTENANCE_TOKEN] == "maintenance-token"
    assert result["data"][CONF_CALLBACK_BASE_URL] == "http://192.0.2.10:8123"
    assert result["data"][CONF_VIDEO_ENABLED] is True
    assert result["data"][CONF_CREATE_HOMEASSISTANT_USER] is False
    assert result["data"][CONF_DOOR_AUDIO_LEVEL_DB] == DEFAULT_DOOR_AUDIO_LEVEL_DB
    assert result["data"][CONF_AUDIO_FINE_GAIN_DB] == 2
    assert result["data"][CONF_DEVICE_ACTIVATION_MODE] == DEVICE_ACTIVATION_MODE_MANUAL
    assert result["data"][CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P] == "02"
    assert result["data"][CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N] == "01"
    assert result["data"][CONF_DEVICE_ACTIVATIONS] == [
        {
            "address": "10",
            "addressMode": "manual",
            "id": "front_lock",
            "name": "Front lock",
            "type": "lock",
        }
    ]
    assert result["data"][CONF_DEVICE_UI_ENABLED] is True
    assert result["data"][CONF_ALARM_ENTITY_ID] == "alarm_control_panel.home"
    assert result["data"][CONF_ALARM_PAGE_ENTITY_ID] == "button.stair_light"
    assert result["data"][CONF_WEATHER_ENTITY_ID] == "weather.home"
    assert result["data"][CONF_DASHBOARD_ENTITIES] == ["switch.entry"]
    assert result["data"][CONF_DASHBOARD_PREVENT_RETURN] is True
    assert result["data"][CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES] == {
        "switch.entry": {"name": "custom", "custom_name": "Entry", "page": "Doors"}
    }
    assert result["data"][CONF_DASHBOARD_PAGES] == [
        {"name": "C300X", "order": 1},
        {"name": "Doors", "order": 2},
    ]
    assert result["data"][CONF_ACTIONS] == {
        "standby": {
            "data": {},
            "domain": "button",
            "service": "press",
            "target": {},
        }
    }

    # Saving an area again without a change stores the same settings.
    saved = dict(entry.options)
    for step_id in ("connection", "features", "dashboard", "dashboard_alarm"):
        flow, form = _options_area(entry, step_id)
        # The form posts a prefilled field as it is shown.
        shown = {
            str(key): key.description["suggested_value"]
            for key in form["data_schema"].schema
            if isinstance(getattr(key, "description", None), dict)
            and "suggested_value" in key.description
        }
        result = asyncio.run(
            getattr(flow, f"async_step_{step_id}")(form["data_schema"](shown))
        )
        assert (result["type"], result["step_id"]) == ("menu", "init"), (step_id, result)
        assert entry.options == saved, step_id


def test_reconfigure_flow_runs_connection_features_and_dashboard_pages(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    entry = SimpleNamespace(
        update_listeners=[object()],
        unique_id="c300x-stable-id",
        data={
            CONF_AGENT_HOST: "old-agent.local",
            CONF_AGENT_PORT: 8091,
            CONF_AGENT_TOKEN: "old-token",
            CONF_MAINTENANCE_TOKEN: "",
            CONF_CALLBACK_BASE_URL: "",
            CONF_VIDEO_ENABLED: False,
            CONF_CREATE_HOMEASSISTANT_USER: False,
            CONF_DEVICE_ACTIVATION_MODE: DEVICE_ACTIVATION_MODE_AUTO,
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: DEFAULT_STAIR_LIGHT_P,
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: DEFAULT_STAIR_LIGHT_N,
            CONF_ALARM_ENTITY_ID: "",
            CONF_ALARM_PAGE_ENTITY_ID: "",
            CONF_WEATHER_ENTITY_ID: "",
            CONF_DASHBOARD_ENTITIES: [],
            CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES: {},
            CONF_ACTIONS: {},
            CONF_DASHBOARD_PREVENT_RETURN: False,
            CONF_DASHBOARD_DYNAMIC_HOMEPAGE: True,
            CONF_VIDEO_PORT: 6554,
            CONF_VIDEO_STREAM_PATH: DEFAULT_VIDEO_STREAM_PATH,
            CONF_DEVICE_UI_ENABLED: False,
        },
        options={},
        runtime_data=SimpleNamespace(qml_patch_status={"available": True, "patched": True}),
    )
    flow = BticinoC300XConfigFlow()
    flow.hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_update_entry=lambda *_args, **_kwargs: None,
        )
    )
    flow._get_reconfigure_entry = lambda: entry  # type: ignore[method-assign]
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]

    async def async_set_unique_id(unique_id: str, **_kwargs: object) -> None:
        calls.append(f"unique:{unique_id}")

    def abort_if_unique_id_mismatch() -> None:
        calls.append("mismatch_check")

    def update_and_abort(target: object, *, data_updates: dict[str, object], options: dict[str, object]) -> dict[str, object]:
        calls.append("update")
        assert target is entry
        return {"type": "abort", "data_updates": data_updates}

    async def qml_patch_description_placeholders(_entry: object) -> dict[str, str]:
        return {"qml_patch_status": "patched"}

    monkeypatch.setattr(
        "custom_components.bticino_c300x.config_flow._async_qml_patch_description_placeholders",
        qml_patch_description_placeholders,
    )
    flow.async_set_unique_id = async_set_unique_id  # type: ignore[method-assign]
    flow._abort_if_unique_id_mismatch = abort_if_unique_id_mismatch  # type: ignore[method-assign]
    flow.async_update_and_abort = update_and_abort  # type: ignore[method-assign]

    features_form = asyncio.run(
        flow.async_step_reconfigure(
            {
                CONF_AGENT_HOST: "agent.local",
                CONF_AGENT_PORT: 8092,
                CONF_AGENT_TOKEN: "agent-token",
                CONF_MAINTENANCE_TOKEN: "maintenance-token",
                CONF_CALLBACK_BASE_URL: "http://192.0.2.20:8123",
                CONF_ROTATE_SHARED_SECRET: False,
            }
        )
    )
    snapshot_form = asyncio.run(
        flow.async_step_reconfigure_features(
            {
                CONF_VIDEO_ENABLED: True,
                CONF_CREATE_HOMEASSISTANT_USER: True,
            }
        )
    )
    # With video on, the visitor image settings follow as a step of their own.
    assert snapshot_form["step_id"] == "reconfigure_visitor_snapshot"
    activation_form = asyncio.run(
        flow.async_step_reconfigure_visitor_snapshot(snapshot_form["data_schema"]({}))
    )
    _set_manual_stair_light(flow, flow.async_step_reconfigure_device_activations, "02", "03")
    asyncio.run(flow.async_step_reconfigure_device_activations({"inventory_action": "manual"}))
    activation_item_form = asyncio.run(flow.async_step_manual_functions({
        CONF_DEVICE_ACTIVATION_FLOW_ACTION: DEVICE_ACTIVATION_FLOW_ACTION_ADD,
    }))
    activation_manage_form = asyncio.run(
        flow.async_step_manual_function(
            {
                CONF_DEVICE_ACTIVATION_ITEM_ID: "front_lock",
                CONF_DEVICE_ACTIVATION_ITEM_NAME: "Front lock",
                CONF_DEVICE_ACTIVATION_ITEM_TYPE: "lock",
                CONF_DEVICE_ACTIVATION_ITEM_ADDRESS: "10",
            }
        )
    )
    alarm_form = asyncio.run(
        flow.async_step_reconfigure_device_activations(
            {CONF_DEVICE_ACTIVATION_FLOW_ACTION: DEVICE_ACTIVATION_FLOW_ACTION_DONE}
        )
    )
    dashboard_form = asyncio.run(
        flow.async_step_reconfigure_dashboard_alarm(
            {
                CONF_ALARM_ENTITY_ID: "alarm_control_panel.home",
                CONF_ALARM_PAGE_ENTITY_ID: "button.stair_light",
            }
        )
    )
    pages_form = asyncio.run(
        flow.async_step_reconfigure_dashboard(
            {
                CONF_DEVICE_UI_ENABLED: True,
                CONF_DASHBOARD_DYNAMIC_HOMEPAGE: "side_by_side",
                CONF_ACTIONS_JSON: "",
                CONF_DASHBOARD_PREVENT_RETURN: True,
            }
        )
    )
    entity_display_form = asyncio.run(
        flow.async_step_reconfigure_dashboard_pages(
            {
                "page_1": {
                    "weather_entity_id": "weather.home",
                    "entities": ["select.forwarding"],
                }
            }
        )
    )
    result = asyncio.run(
        flow.async_step_reconfigure_dashboard_entity_display(
            entity_display_form["data_schema"]({
                "Status page \u203a Forwarding": {
                    "Secondary line": "last_changed",
                },
                "Alarm page \u203a Stair Light": {},
            })
        )
    )

    assert features_form["step_id"] == "reconfigure_features"
    assert activation_form["step_id"] == "reconfigure_device_activations"
    assert activation_item_form["step_id"] == "manual_function"
    assert activation_manage_form["step_id"] == "manual_functions"
    assert alarm_form["step_id"] == "reconfigure_dashboard_alarm"
    assert dashboard_form["step_id"] == "reconfigure_dashboard"
    assert pages_form["step_id"] == "reconfigure_dashboard_pages"
    assert entity_display_form["step_id"] == "reconfigure_dashboard_entity_display"
    assert result["type"] == "abort"
    assert result["data_updates"][CONF_AGENT_HOST] == "agent.local"
    assert result["data_updates"][CONF_AGENT_PORT] == 8092
    assert result["data_updates"][CONF_CALLBACK_BASE_URL] == "http://192.0.2.20:8123"
    assert result["data_updates"][CONF_CREATE_HOMEASSISTANT_USER] is True
    # The start after the reload applies the Display setting.
    assert result["data_updates"][CONF_DISPLAY_SETTING_PENDING] is True
    assert result["data_updates"][CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P] == "02"
    assert result["data_updates"][CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N] == "03"
    assert result["data_updates"][CONF_DEVICE_ACTIVATIONS] == [
        {
            "address": "10",
            "addressMode": "manual",
            "id": "front_lock",
            "name": "Front lock",
            "type": "lock",
        }
    ]
    assert result["data_updates"][CONF_ALARM_ENTITY_ID] == "alarm_control_panel.home"
    assert result["data_updates"][CONF_ALARM_PAGE_ENTITY_ID] == "button.stair_light"
    assert result["data_updates"][CONF_WEATHER_ENTITY_ID] == "weather.home"
    assert result["data_updates"][CONF_DASHBOARD_DYNAMIC_HOMEPAGE] is False
    assert result["data_updates"][CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES] == {
        "select.forwarding": {
            "secondary": "last_changed",
            "page": "C300X",
        }
    }
    assert result["data_updates"][CONF_DASHBOARD_ENTITIES] == ["select.forwarding"]
    assert result["data_updates"][CONF_DASHBOARD_PAGES] == [{"name": "C300X", "order": 1}]
    assert calls == ["unique:c300x-stable-id", "mismatch_check", "update"]


def test_options_flow_invalid_connection_stays_on_connection_page() -> None:
    entry = SimpleNamespace(data={}, options={}, runtime_data=None)
    flow = BticinoC300XOptionsFlow(entry)
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]

    result = asyncio.run(
        flow.async_step_connection(
            {
                CONF_AGENT_HOST: "",
                CONF_AGENT_PORT: 8091,
                CONF_AGENT_TOKEN: "",
                CONF_MAINTENANCE_TOKEN: "",
                CONF_CALLBACK_BASE_URL: "",
            }
        )
    )

    assert result["step_id"] == "connection"
    assert result["errors"] == {CONF_AGENT_HOST: "invalid_agent_host"}


def test_reconfigure_finish_rotates_secrets_and_clears_stale_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    option_updates: list[dict[str, object]] = []
    calls: list[str] = []
    entry = SimpleNamespace(
        data={}, update_listeners=[object()],
        unique_id="c300x-stable-id",
        options={
            CONF_AGENT_HOST: "old-option.local",
            CONF_VIDEO_ENABLED: False,
            CONF_DASHBOARD_PREVENT_RETURN: False,
            "keep": "value",
        },
    )
    flow = BticinoC300XConfigFlow()
    flow.hass = SimpleNamespace(
        config_entries=SimpleNamespace(
            async_update_entry=lambda target, **kwargs: option_updates.append(
                kwargs["options"]
            )
        )
    )
    flow._reconfigure_connection = {
        CONF_AGENT_HOST: "agent.local",
        CONF_AGENT_PORT: 8091,
        CONF_AGENT_TOKEN: "agent-token",
        CONF_MAINTENANCE_TOKEN: "maintenance-token",
        CONF_CALLBACK_BASE_URL: "http://192.0.2.10:8123",
        CONF_ROTATE_SHARED_SECRET: True,
    }
    flow._get_reconfigure_entry = lambda: entry  # type: ignore[method-assign]

    async def async_set_unique_id(unique_id: str, **_kwargs: object) -> None:
        calls.append(f"unique:{unique_id}")

    def abort_if_unique_id_mismatch() -> None:
        calls.append("mismatch_check")

    def update_and_abort(target: object, *, data_updates: dict[str, object], options: dict[str, object]) -> dict[str, object]:
        assert target is entry
        option_updates.append(options)
        return {"type": "abort", "data_updates": data_updates}

    secret_values = iter(["shared-secret", "event-secret"])
    monkeypatch.setattr(
        config_flow_module.secrets,
        "token_urlsafe",
        lambda _length: next(secret_values),
    )
    flow.async_set_unique_id = async_set_unique_id  # type: ignore[method-assign]
    flow._abort_if_unique_id_mismatch = abort_if_unique_id_mismatch  # type: ignore[method-assign]
    flow.async_update_and_abort = update_and_abort  # type: ignore[method-assign]

    result = asyncio.run(
        flow._async_finish_reconfigure(
            {
                CONF_VIDEO_ENABLED: True,
                CONF_CREATE_HOMEASSISTANT_USER: True,
                CONF_DEVICE_UI_ENABLED: False,
            }
        )
    )

    assert calls == ["unique:c300x-stable-id", "mismatch_check"]
    assert option_updates == [
        {
            CONF_DASHBOARD_PREVENT_RETURN: False,
            "keep": "value",
        }
    ]
    assert result["data_updates"][CONF_AGENT_HOST] == "agent.local"
    assert result["data_updates"][CONF_VIDEO_ENABLED] is True
    assert result["data_updates"][CONF_SHARED_SECRET] == "shared-secret"
    assert result["data_updates"][CONF_EVENT_WEBHOOK_TOKEN] == "event-secret"
    assert CONF_ROTATE_SHARED_SECRET not in result["data_updates"]


def test_options_flow_opens_every_area_from_the_saved_settings() -> None:
    """An area opened from the menu shows its own form, not another one.

    The flow used to be one chain, and a step reached without the steps
    before it sent the user back to the start.
    """

    entry = SimpleNamespace(
        data={
            CONF_AGENT_HOST: "agent.local",
            CONF_AGENT_PORT: 8091,
            CONF_AGENT_TOKEN: "",
            CONF_MAINTENANCE_TOKEN: "",
            CONF_CALLBACK_BASE_URL: "",
            CONF_VIDEO_ENABLED: False,
            CONF_CREATE_HOMEASSISTANT_USER: False,
            CONF_DEVICE_ACTIVATION_MODE: DEVICE_ACTIVATION_MODE_AUTO,
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: DEFAULT_STAIR_LIGHT_P,
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: DEFAULT_STAIR_LIGHT_N,
            CONF_ALARM_ENTITY_ID: "",
            CONF_ALARM_PAGE_ENTITY_ID: "",
            CONF_WEATHER_ENTITY_ID: "",
            CONF_DASHBOARD_ENTITIES: ["light.room"],
            CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES: {},
            CONF_ACTIONS: {},
            CONF_DASHBOARD_PREVENT_RETURN: False,
            CONF_DASHBOARD_DYNAMIC_HOMEPAGE: True,
            CONF_VIDEO_PORT: 6554,
            CONF_VIDEO_STREAM_PATH: DEFAULT_VIDEO_STREAM_PATH,
            CONF_DEVICE_UI_ENABLED: True,
        },
        options={},
        runtime_data=None,
    )

    menu = _options_menu_of(entry)
    assert menu == [
        "connection", "video_audio", "device_activations",
        "dashboard", "dashboard_page_list", "dashboard_entity_display", "dashboard_alarm",
    ]
    for step_id in menu:
        flow, form = _options_area(entry, step_id)
        assert form["step_id"] == step_id
        assert not form.get("errors")
        if step_id != "dashboard_page_list":
            continue
        # The page list is a menu; each of its entries opens the pages form.
        for page in form["menu_options"][:-1]:
            page_form = asyncio.run(getattr(flow, f"async_step_{page}")())
            assert page_form["step_id"] == "dashboard_pages"
            assert not page_form.get("errors")

    # Tiles need something to show: without an entity the menu leaves them out.
    entry.data[CONF_DASHBOARD_ENTITIES] = []
    assert _options_menu_of(entry) == [
        "connection", "video_audio", "device_activations",
        "dashboard", "dashboard_page_list", "dashboard_alarm",
    ]


def test_options_flow_invalid_feature_input_stays_on_features_page() -> None:
    entry = SimpleNamespace(data={}, options={}, runtime_data=None)
    flow = BticinoC300XOptionsFlow(entry)
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]

    result = asyncio.run(
        flow.async_step_features(
            {
                CONF_VIDEO_ENABLED: True,
                CONF_WEBRTC_ICE_POLICY: "prefer_ipv4_ula",
                CONF_DOOR_AUDIO_LEVEL_DB: 21,
                CONF_AUDIO_FINE_GAIN_DB: -21,
            }
        )
    )

    assert result["step_id"] == "features"
    assert result["errors"] == {
        CONF_DOOR_AUDIO_LEVEL_DB: "invalid_audio_level",
        CONF_AUDIO_FINE_GAIN_DB: "invalid_audio_level",
    }
    assert result["data_schema"]({})[CONF_WEBRTC_ICE_POLICY] == "prefer_ipv4_ula"


def test_reconfigure_invalid_connection_stays_on_reconfigure_page() -> None:
    entry = SimpleNamespace(
        data={
            CONF_AGENT_HOST: "agent.local",
            CONF_AGENT_PORT: 8091,
            CONF_AGENT_TOKEN: "",
            CONF_MAINTENANCE_TOKEN: "",
            CONF_CALLBACK_BASE_URL: "",
        },
        options={},
    )
    flow = BticinoC300XConfigFlow()
    flow._get_reconfigure_entry = lambda: entry  # type: ignore[method-assign]
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]

    result = asyncio.run(
        flow.async_step_reconfigure(
            {
                CONF_AGENT_HOST: "",
                CONF_AGENT_PORT: 8091,
                CONF_AGENT_TOKEN: "",
                CONF_MAINTENANCE_TOKEN: "",
                CONF_CALLBACK_BASE_URL: "",
                CONF_ROTATE_SHARED_SECRET: False,
            }
        )
    )

    assert result["step_id"] == "reconfigure"
    assert result["errors"] == {CONF_AGENT_HOST: "invalid_agent_host"}


def test_reconfigure_invalid_audio_level_redisplays_features_page() -> None:
    entry = SimpleNamespace(data={}, options={}, runtime_data=None)
    flow = BticinoC300XConfigFlow()
    flow._get_reconfigure_entry = lambda: entry  # type: ignore[method-assign]
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]

    result = asyncio.run(
        flow.async_step_reconfigure_features(
            {
                CONF_VIDEO_ENABLED: True,
                CONF_DOOR_AUDIO_LEVEL_DB: "bad",
                CONF_AUDIO_FINE_GAIN_DB: "worse",
            }
        )
    )

    assert result["step_id"] == "reconfigure_features"
    assert result["errors"] == {
        CONF_DOOR_AUDIO_LEVEL_DB: "invalid_audio_level",
        CONF_AUDIO_FINE_GAIN_DB: "invalid_audio_level",
    }


def test_reconfigure_missing_state_redirects_to_current_pages() -> None:
    entry = SimpleNamespace(
        data={
            CONF_AGENT_HOST: "agent.local",
            CONF_AGENT_PORT: 8091,
            CONF_AGENT_TOKEN: "",
            CONF_MAINTENANCE_TOKEN: "",
            CONF_CALLBACK_BASE_URL: "",
            CONF_VIDEO_ENABLED: False,
            CONF_CREATE_HOMEASSISTANT_USER: False,
            CONF_DEVICE_ACTIVATION_MODE: DEVICE_ACTIVATION_MODE_AUTO,
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: DEFAULT_STAIR_LIGHT_P,
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: DEFAULT_STAIR_LIGHT_N,
            CONF_ALARM_ENTITY_ID: "",
            CONF_ALARM_PAGE_ENTITY_ID: "",
            CONF_WEATHER_ENTITY_ID: "",
            CONF_DASHBOARD_ENTITIES: [],
            CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES: {},
            CONF_ACTIONS: {},
            CONF_DASHBOARD_PREVENT_RETURN: False,
            CONF_DASHBOARD_DYNAMIC_HOMEPAGE: True,
            CONF_VIDEO_PORT: 6554,
            CONF_VIDEO_STREAM_PATH: DEFAULT_VIDEO_STREAM_PATH,
            CONF_DEVICE_UI_ENABLED: False,
        },
        options={},
        runtime_data=None,
    )
    flow = BticinoC300XConfigFlow()
    flow._get_reconfigure_entry = lambda: entry  # type: ignore[method-assign]
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]

    dashboard_redirect = asyncio.run(flow.async_step_reconfigure_dashboard())
    entity_redirect = asyncio.run(flow.async_step_reconfigure_dashboard_entity_display())

    assert dashboard_redirect["step_id"] == "reconfigure_features"
    assert entity_redirect["step_id"] == "reconfigure_features"


class _FakeQmlPatchApi:
    def __init__(self, status: dict[str, object]) -> None:
        self._status = status
        self.calls = 0

    async def async_qml_patch_status(self) -> dict[str, object]:
        self.calls += 1
        return self._status


def _schema_key_names(schema: vol.Schema) -> list[str]:
    return [getattr(key, "schema", key) for key in schema.schema]


@pytest.mark.parametrize("value", ["nan", "NaN", float("nan"), "inf", "-inf", float("inf")])
def test_audio_levels_reject_values_that_are_not_finite(value) -> None:
    """NaN is neither below nor above the range, so a plain range check passes it."""

    from custom_components.bticino_c300x.config_audio import (
        audio_fine_gain_db,
        audio_fine_gain_db_or_default,
        door_audio_level_db,
    )

    for validator in (door_audio_level_db, audio_fine_gain_db):
        with pytest.raises(vol.Invalid):
            validator(value)
    assert audio_fine_gain_db_or_default(value, 0) == 0


def test_alarmo_is_kept_when_the_display_patch_is_switched_off() -> None:
    """The alarm commands read the alarm entity without the display.

    Switching the Display patch off used to clear it, and the alarm service
    then failed with "alarm entity is not configured". What only the display
    uses, the weather, the entities and the actions, still goes with the patch.
    """

    data, errors = _feature_input(
        {
            CONF_DEVICE_UI_ENABLED: False,
            CONF_ALARM_ENTITY_ID: "alarm_control_panel.home",
            CONF_ALARM_PAGE_ENTITY_ID: "switch.stair_light",
            CONF_WEATHER_ENTITY_ID: "weather.home",
            CONF_DASHBOARD_ENTITIES: ["light.room"],
        }
    )

    assert errors == {}
    assert data[CONF_ALARM_ENTITY_ID] == "alarm_control_panel.home"
    assert data[CONF_ALARM_PAGE_ENTITY_ID] == "switch.stair_light"
    assert data[CONF_WEATHER_ENTITY_ID] == ""
    assert data[CONF_DASHBOARD_ENTITIES] == []
    # A wrong entity is refused with the patch off as well.
    _data, errors = _feature_input(
        {CONF_DEVICE_UI_ENABLED: False, CONF_ALARM_ENTITY_ID: "light.hall"}
    )
    assert errors == {CONF_ALARM_ENTITY_ID: "invalid_alarm_entity"}


@pytest.mark.parametrize("value", ["²", "٣", "¹²", "1²", "１"])
def test_a_stair_light_part_with_a_digit_that_int_cannot_read_is_invalid(value) -> None:
    """str.isdigit() is true for a superscript two, but int() cannot read it.

    The ValueError that followed was not a vol.Invalid, so typing such a
    character ended the flow step in an unhandled exception.
    """

    from custom_components.bticino_c300x.activation_address import normalize_stair_light_part

    with pytest.raises(vol.Invalid):
        normalize_stair_light_part(value, default="00")
    assert normalize_stair_light_part("7", default="00") == "07"
    assert normalize_stair_light_part("", default="03") == "03"


def test_alarmo_has_its_own_step_after_the_activations_and_is_kept_without_the_patch() -> None:
    """New setup and reconfigure ask for Alarmo right after the activations.

    The alarm commands do not need the Display patch, so Alarmo stays set when
    the patch is off.
    """

    flow = BticinoC300XConfigFlow()
    flow._setup_feature_data = {CONF_VIDEO_ENABLED: False}
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]
    flow.add_suggested_values_to_schema = lambda schema, _values: schema  # type: ignore[method-assign]
    flow.async_create_entry = lambda **kwargs: {"type": "create_entry", **kwargs}  # type: ignore[method-assign]
    flow._async_create_setup_entry = lambda feature_data: asyncio.sleep(0, {"data": feature_data})  # type: ignore[method-assign]

    form = asyncio.run(flow.async_step_user_dashboard_alarm())
    assert form["step_id"] == "user_dashboard_alarm"
    assert [str(key) for key in form["data_schema"].schema] == [
        CONF_ALARM_ENTITY_ID, CONF_ALARM_PAGE_ENTITY_ID,
    ]
    # A wrong entity is reported on its field and the form stays.
    wrong = asyncio.run(flow.async_step_user_dashboard_alarm({CONF_ALARM_ENTITY_ID: "light.hall"}))
    assert wrong["step_id"] == "user_dashboard_alarm"
    assert wrong["errors"] == {CONF_ALARM_ENTITY_ID: "invalid_alarm_entity"}

    next_form = asyncio.run(flow.async_step_user_dashboard_alarm({
        CONF_ALARM_ENTITY_ID: "alarm_control_panel.home",
        CONF_ALARM_PAGE_ENTITY_ID: "switch.stair_light",
    }))
    assert next_form["step_id"] == "user_dashboard"
    result = asyncio.run(flow.async_step_user_dashboard({CONF_DEVICE_UI_ENABLED: False}))
    assert result["data"][CONF_DEVICE_UI_ENABLED] is False
    assert result["data"][CONF_ALARM_ENTITY_ID] == "alarm_control_panel.home"
    assert result["data"][CONF_ALARM_PAGE_ENTITY_ID] == "switch.stair_light"

    data, errors = _feature_input({
        CONF_DEVICE_UI_ENABLED: False,
        CONF_ALARM_ENTITY_ID: "alarm_control_panel.home",
        CONF_ALARM_PAGE_ENTITY_ID: "switch.stair_light",
        CONF_WEATHER_ENTITY_ID: "weather.home",
    })
    assert errors == {}
    assert data[CONF_ALARM_ENTITY_ID] == "alarm_control_panel.home"
    assert data[CONF_ALARM_PAGE_ENTITY_ID] == "switch.stair_light"
    # The weather belongs to the display and goes with the patch.
    assert data[CONF_WEATHER_ENTITY_ID] == ""


@pytest.mark.parametrize(
    ("host", "port", "errors"),
    [
        ("192.0.2.5", 8091, {}),
        ("c300x.local", 1, {}),
        ("fe80::1%eth0", 65535, {}),
        ("[2001:db8::5]", 8091, {}),
        ("192.0.2.5:8091", 8091, {"agent_host": "invalid_agent_host"}),
        ("http://c300x", 8091, {"agent_host": "invalid_agent_host"}),
        ("c300x local", 8091, {"agent_host": "invalid_agent_host"}),
        ("192.0.2.5", 70000, {"agent_port": "invalid_agent_port"}),
        ("192.0.2.5", 0, {"agent_port": "invalid_agent_port"}),
    ],
)
def test_connection_input_checks_the_address_and_the_port(host, port, errors) -> None:
    from custom_components.bticino_c300x.config_flow_input import (
        _initial_connection_input,
    )

    values = {"agent_host": host, "agent_port": port}

    assert _initial_connection_input(values)[1] == errors
    assert _connection_input(values)[1] == errors


def test_user_dashboard_reports_a_broken_action_list_before_the_pages_form() -> None:
    """Reported at the end, the error cost the user the pages and tiles just entered."""

    flow = BticinoC300XConfigFlow()
    flow._setup_connection = {
        CONF_NAME: "Door",
        CONF_AGENT_HOST: "c300x.local",
        CONF_AGENT_PORT: 8091,
    }
    flow._setup_feature_data = {CONF_VIDEO_ENABLED: True}
    flow.async_show_form = lambda **kwargs: kwargs  # type: ignore[method-assign]

    broken = asyncio.run(
        flow.async_step_user_dashboard(
            {CONF_DEVICE_UI_ENABLED: True, CONF_ACTIONS_JSON: "{not json"}
        )
    )
    fine = asyncio.run(
        flow.async_step_user_dashboard({CONF_DEVICE_UI_ENABLED: True, CONF_ACTIONS_JSON: ""})
    )

    assert broken["step_id"] == "user_dashboard"
    assert broken["errors"] == {CONF_ACTIONS_JSON: "invalid_action_map"}
    assert fine["step_id"] == "user_dashboard_pages"


def _entry_with_saved_keys() -> SimpleNamespace:
    return SimpleNamespace(
        data={
            CONF_AGENT_HOST: "agent.local",
            CONF_AGENT_PORT: 8091,
            CONF_AGENT_TOKEN: "saved-agent-key",
            CONF_MAINTENANCE_TOKEN: "saved-maintenance-key",
            CONF_CALLBACK_BASE_URL: "http://192.0.2.10:8123",
        },
        options={},
    )


def test_connection_forms_do_not_show_the_saved_keys() -> None:
    entry = _entry_with_saved_keys()

    for schema in (
        _options_connection_schema(entry),
        _reconfigure_connection_schema_from_current(entry),
    ):
        shown = schema({CONF_AGENT_HOST: "agent.local"})
        assert shown[CONF_AGENT_TOKEN] == ""
        assert shown[CONF_MAINTENANCE_TOKEN] == ""
        assert "saved-agent-key" not in repr(schema.schema)
        assert "saved-maintenance-key" not in repr(schema.schema)
        for key in schema.schema:
            default = getattr(key, "default", None)
            value = default() if callable(default) else default
            assert value not in ("saved-agent-key", "saved-maintenance-key")


def test_connection_input_keeps_a_saved_key_for_an_empty_field() -> None:
    saved = _current_connection_options(_entry_with_saved_keys())
    page = {CONF_AGENT_HOST: "agent.local", CONF_AGENT_PORT: 8091}

    kept, errors = _connection_input(
        {**page, CONF_AGENT_TOKEN: "", CONF_MAINTENANCE_TOKEN: "  "},
        saved=saved,
    )
    assert errors == {}
    assert kept[CONF_AGENT_TOKEN] == "saved-agent-key"
    assert kept[CONF_MAINTENANCE_TOKEN] == "saved-maintenance-key"

    changed, errors = _connection_input(
        {**page, CONF_AGENT_TOKEN: "new-agent", CONF_MAINTENANCE_TOKEN: "new-maint"},
        saved=saved,
    )
    assert errors == {}
    assert changed[CONF_AGENT_TOKEN] == "new-agent"
    assert changed[CONF_MAINTENANCE_TOKEN] == "new-maint"


def test_options_inventory_does_not_pass_cached_station_rows_off_as_a_successful_read() -> None:
    entry = SimpleNamespace(
        data={CONF_AGENT_HOST: "agent.local"},
        options={"device_activations": [
            {"id": "gate", "name": "Gate", "type": "actuator", "addressMode": "manual", "address": "25"},
        ]},
        runtime_data=SimpleNamespace(activations={"items": [
            {"id": "station_lock_21", "name": "Old lock", "type": "lock", "address": "21", "source": "station"},
        ]}), entry_id="entry-station-activations",
    )
    _, form = _options_area(entry, "device_activations")
    shown = form["description_placeholders"]
    assert shown["manual_records"] == "- Actuator · Gate · 25"
    assert "unavailable" in shown["station_records"]
    assert "Old lock" not in str(shown)
