"""Config-flow feature defaults and schemas for BTicino C300X."""

from __future__ import annotations

from typing import Any

from .config_audio import (
    audio_fine_gain_db_or_default,
    door_audio_level_db_or_default,
    hum_filter_or_default,
)
from .config_flow_audio_codec import audio_codec_offered
from .config_flow_dashboard import (
    dashboard_entity_display_overrides as _dashboard_entity_display_overrides,
)
from .config_flow_dashboard import (
    dashboard_entity_ids as _dashboard_entity_ids,
)
from .config_flow_forms import actions_json as _actions_json
from .config_schemas import (
    entry_features_schema as _entry_features_schema,
)
from .config_schemas import (
    reconfigure_connection_schema as _reconfigure_connection_schema,
)
from .config_snapshots import SNAPSHOT_DEFAULTS
from .const import (
    CONF_ACTIONS,
    CONF_ACTIONS_JSON,
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_ALARM_ENTITY_ID,
    CONF_ALARM_PAGE_ENTITY_ID,
    CONF_AUDIO_FINE_GAIN_DB,
    CONF_CALLBACK_BASE_URL,
    CONF_CREATE_HOMEASSISTANT_USER,
    CONF_DASHBOARD_DYNAMIC_HOMEPAGE,
    CONF_DASHBOARD_ENTITIES,
    CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES,
    CONF_DASHBOARD_NAVIGATION,
    CONF_DASHBOARD_PAGES,
    CONF_DASHBOARD_PREVENT_RETURN,
    CONF_DASHBOARD_STATUS_PAGE_ENABLED,
    CONF_DASHBOARD_VISITORS,
    CONF_DEVICE_ACTIVATION_MODE,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P,
    CONF_DEVICE_ACTIVATIONS,
    CONF_DEVICE_UI_ENABLED,
    CONF_DOOR_AUDIO_LEVEL_DB,
    CONF_ENERGY_PAGE,
    CONF_HA_DASHBOARD_PAGE,
    CONF_HUM_FILTER,
    CONF_LOCAL_DOOR_EVENTS_ONLY,
    CONF_LOCAL_LIGHT_EVENTS_ONLY,
    CONF_MAINTENANCE_TOKEN,
    CONF_NATIVE_TWO_WAY_AUDIO,
    CONF_SMARTPHONE_RING_HA,
    CONF_STAIR_LIGHT_ON_TIME,
    CONF_VIDEO_ENABLED,
    CONF_WEATHER_ENTITY_ID,
    CONF_WEBRTC_ICE_POLICY,
    CREATE_HOMEASSISTANT_USER_DEFAULT,
    DEFAULT_AGENT_PORT,
    DEFAULT_AUDIO_FINE_GAIN_DB,
    DEFAULT_DASHBOARD_DYNAMIC_HOMEPAGE,
    DEFAULT_DOOR_AUDIO_LEVEL_DB,
    DEFAULT_HUM_FILTER,
    DEFAULT_STAIR_LIGHT_N,
    DEFAULT_STAIR_LIGHT_P,
    DEFAULT_WEBRTC_ICE_POLICY,
    DEVICE_ACTIVATION_MODE_AUTO,
    WEBRTC_ICE_POLICIES,
)
from .dashboard_config import configured_dashboard_prevent_return
from .dashboard_energy import normalize_energy_page
from .dashboard_entities import normalize_dashboard_pages
from .dashboard_optional_config import OPTIONAL_PAGE_KEYS, optional_page_values
from .dashboard_page_order import dashboard_navigation
from .display_support import entry_display_supported
from .entry_config import (
    entry_config_value,
    entry_create_homeassistant_user,
    entry_video_enabled,
)
from .entry_types import BticinoC300XConfigEntry
from .ha_dashboard_page import normalize_ha_dashboard_page
from .schema_compat import vol

# Reconfigure writes only the connection. An option of the same name, left
# from an earlier options form, would shadow the new value: it is removed.
RECONFIGURED_OPTION_KEYS = frozenset(
    {
        CONF_AGENT_HOST,
        CONF_AGENT_PORT,
        CONF_AGENT_TOKEN,
        CONF_CALLBACK_BASE_URL,
        CONF_MAINTENANCE_TOKEN,
    }
)


def webrtc_ice_policy_or_default(value: Any) -> str:
    """Return a valid WebRTC ICE policy, falling back to the default."""

    policy = str(value or DEFAULT_WEBRTC_ICE_POLICY).strip()
    return policy if policy in WEBRTC_ICE_POLICIES else DEFAULT_WEBRTC_ICE_POLICY


# The options forms that share the feature fields.
GENERAL_FIELDS = (CONF_VIDEO_ENABLED, CONF_SMARTPHONE_RING_HA)
LIVE_CONNECTION_FIELDS = (CONF_WEBRTC_ICE_POLICY,)
# The hum filter shows only where the agent reports it (hum_filters).
AUDIO_LEVEL_FIELDS = (CONF_DOOR_AUDIO_LEVEL_DB, CONF_AUDIO_FINE_GAIN_DB, CONF_HUM_FILTER, CONF_NATIVE_TWO_WAY_AUDIO)


def options_features_schema(
    config_entry: BticinoC300XConfigEntry,
    *,
    video_enabled: bool | None = None,
    smartphone_ring_ha: bool | None = None,
    webrtc_ice_policy: str | None = None,
    native_two_way_audio: bool | None = None,
    hum_filters: tuple[str, ...] = (),
    fields: tuple[str, ...],
) -> vol.Schema:
    """Return the schema of the options form that shows these feature fields."""

    default_video_enabled = (
        entry_video_enabled(config_entry)
        if video_enabled is None
        else bool(video_enabled)
    )
    if CONF_VIDEO_ENABLED in fields and video_enabled is None:
        default_video_enabled = default_video_enabled and entry_create_homeassistant_user(config_entry)
    default_audio_fine_gain_db = audio_fine_gain_db_or_default(
        _config_default(
            config_entry,
            CONF_AUDIO_FINE_GAIN_DB,
            DEFAULT_AUDIO_FINE_GAIN_DB,
        ),
        DEFAULT_AUDIO_FINE_GAIN_DB,
    )
    default_door_audio_level_db = door_audio_level_db_or_default(
        _config_default(
            config_entry,
            CONF_DOOR_AUDIO_LEVEL_DB,
            DEFAULT_DOOR_AUDIO_LEVEL_DB,
        ),
        DEFAULT_DOOR_AUDIO_LEVEL_DB,
    )
    default_webrtc_ice_policy = webrtc_ice_policy_or_default(
        _config_default(config_entry, CONF_WEBRTC_ICE_POLICY, DEFAULT_WEBRTC_ICE_POLICY)
        if webrtc_ice_policy is None
        else webrtc_ice_policy
    )
    schema = _entry_features_schema(
        default_video_enabled,
        default_smartphone_ring_ha=smartphone_ring_default(config_entry, smartphone_ring_ha),
        default_door_audio_level_db=default_door_audio_level_db,
        default_audio_fine_gain_db=default_audio_fine_gain_db,
        default_webrtc_ice_policy=default_webrtc_ice_policy,
        default_native_two_way_audio=(
            _config_default(config_entry, CONF_NATIVE_TWO_WAY_AUDIO, False) is True
            if native_two_way_audio is None
            else native_two_way_audio
        ),
        default_hum_filter=_saved_hum_filter(config_entry) if hum_filters else None,
        hum_filters=hum_filters,
    )
    # In the order of the form's fields.
    return vol.Schema({
        key: value for field in fields for key, value in schema.schema.items() if key.schema == field
    })


def _saved_hum_filter(config_entry: BticinoC300XConfigEntry) -> str:
    return hum_filter_or_default(_config_default(config_entry, CONF_HUM_FILTER, DEFAULT_HUM_FILTER), DEFAULT_HUM_FILTER)


def smartphone_ring_default(entry: BticinoC300XConfigEntry, submitted: bool | None = None) -> bool | None:
    """Hide a known unsupported choice, but always let an existing opt-in be removed."""

    saved = entry_config_value(entry, CONF_SMARTPHONE_RING_HA) is True
    status = getattr(getattr(entry, "runtime_data", None), "device_user_status", None)
    if not saved and isinstance(status, dict) and status.get("smartphone_ring_ha_supported") is False:
        return None
    if submitted is not None:
        return submitted
    return saved and entry_video_enabled(entry) and entry_create_homeassistant_user(entry)


def keep_smartphone_ring_choice(entry: BticinoC300XConfigEntry, settings: dict[str, Any]) -> None:
    """Preserve an unmanaged legacy route; a saved opt-out must reach the agent."""

    if CONF_SMARTPHONE_RING_HA not in settings:
        return
    enabled = (settings[CONF_SMARTPHONE_RING_HA] is True and settings.get(CONF_VIDEO_ENABLED) is True
               and settings.get(CONF_CREATE_HOMEASSISTANT_USER) is True)
    if enabled or entry_config_value(entry, CONF_SMARTPHONE_RING_HA) is not None:
        settings[CONF_SMARTPHONE_RING_HA] = enabled
    else:
        del settings[CONF_SMARTPHONE_RING_HA]


def current_connection_options(
    config_entry: BticinoC300XConfigEntry,
) -> dict[str, Any]:
    """Return effective connection options for a restarted options flow."""

    return {
        CONF_AGENT_HOST: _config_default(config_entry, CONF_AGENT_HOST, ""),
        CONF_AGENT_PORT: int(
            _config_default(config_entry, CONF_AGENT_PORT, DEFAULT_AGENT_PORT)
        ),
        CONF_AGENT_TOKEN: _config_default(config_entry, CONF_AGENT_TOKEN, ""),
        CONF_MAINTENANCE_TOKEN: _config_default(
            config_entry,
            CONF_MAINTENANCE_TOKEN,
            "",
        ),
        CONF_CALLBACK_BASE_URL: _config_default(
            config_entry,
            CONF_CALLBACK_BASE_URL,
            "",
        ),
    }


def current_feature_options(
    config_entry: BticinoC300XConfigEntry,
) -> dict[str, Any]:
    """Return the effective feature options of the entry."""

    return {
        **{key: _config_default(config_entry, key, default) for key, default in SNAPSHOT_DEFAULTS.items()},
        **optional_page_values({key: _config_default(config_entry, key, {}) for key in OPTIONAL_PAGE_KEYS}),
        CONF_ALARM_ENTITY_ID: _config_default(config_entry, CONF_ALARM_ENTITY_ID, ""),
        CONF_ALARM_PAGE_ENTITY_ID: _config_default(
            config_entry,
            CONF_ALARM_PAGE_ENTITY_ID,
            "",
        ),
        CONF_WEATHER_ENTITY_ID: _config_default(
            config_entry,
            CONF_WEATHER_ENTITY_ID,
            "",
        ),
        CONF_DASHBOARD_ENTITIES: _dashboard_entity_ids(
            _config_default(config_entry, CONF_DASHBOARD_ENTITIES, [])
        ),
        CONF_DASHBOARD_PAGES: list(normalize_dashboard_pages(
            _config_default(config_entry, CONF_DASHBOARD_PAGES, [])
        )),
        CONF_DASHBOARD_VISITORS: _config_default(config_entry, CONF_DASHBOARD_VISITORS, False) is True,
        CONF_DASHBOARD_NAVIGATION: dashboard_navigation(
            _config_default(config_entry, CONF_DASHBOARD_NAVIGATION, None)
        ),
        CONF_ENERGY_PAGE: normalize_energy_page(
            _config_default(config_entry, CONF_ENERGY_PAGE, {})
        ),
        CONF_HA_DASHBOARD_PAGE: normalize_ha_dashboard_page(
            _config_default(config_entry, CONF_HA_DASHBOARD_PAGE, {})
        ),
        CONF_DASHBOARD_STATUS_PAGE_ENABLED: _config_default(
            config_entry, CONF_DASHBOARD_STATUS_PAGE_ENABLED, True
        ) is True,
        CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES: _dashboard_entity_display_overrides(
            _config_default(config_entry, CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES, {})
        ),
        CONF_DASHBOARD_DYNAMIC_HOMEPAGE: bool(
            _config_default(
                config_entry,
                CONF_DASHBOARD_DYNAMIC_HOMEPAGE,
                DEFAULT_DASHBOARD_DYNAMIC_HOMEPAGE,
            )
        ),
        CONF_VIDEO_ENABLED: entry_video_enabled(config_entry),
        CONF_NATIVE_TWO_WAY_AUDIO: (
            _config_default(config_entry, CONF_NATIVE_TWO_WAY_AUDIO, False) is True
        ),
        CONF_DOOR_AUDIO_LEVEL_DB: door_audio_level_db_or_default(
            _config_default(
                config_entry,
                CONF_DOOR_AUDIO_LEVEL_DB,
                DEFAULT_DOOR_AUDIO_LEVEL_DB,
            ),
            DEFAULT_DOOR_AUDIO_LEVEL_DB,
        ),
        CONF_AUDIO_FINE_GAIN_DB: audio_fine_gain_db_or_default(
            _config_default(
                config_entry,
                CONF_AUDIO_FINE_GAIN_DB,
                DEFAULT_AUDIO_FINE_GAIN_DB,
            ),
            DEFAULT_AUDIO_FINE_GAIN_DB,
        ),
        CONF_HUM_FILTER: _saved_hum_filter(config_entry),
        CONF_WEBRTC_ICE_POLICY: webrtc_ice_policy_or_default(
            _config_default(
                config_entry, CONF_WEBRTC_ICE_POLICY, DEFAULT_WEBRTC_ICE_POLICY
            )
        ),
        CONF_CREATE_HOMEASSISTANT_USER: entry_create_homeassistant_user(config_entry),
        CONF_SMARTPHONE_RING_HA: smartphone_ring_default(config_entry) is True,
        CONF_DEVICE_UI_ENABLED: bool(_config_default(config_entry, CONF_DEVICE_UI_ENABLED, False)),
        CONF_ACTIONS: _config_default(config_entry, CONF_ACTIONS, {}),
        # An entry that never saved it shows what the display applies.
        CONF_DASHBOARD_PREVENT_RETURN: configured_dashboard_prevent_return(config_entry),
        CONF_DEVICE_ACTIVATION_MODE: _config_default(
            config_entry,
            CONF_DEVICE_ACTIVATION_MODE,
            DEVICE_ACTIVATION_MODE_AUTO,
        ),
        CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P: _config_default(
            config_entry,
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P,
            DEFAULT_STAIR_LIGHT_P,
        ),
        CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N: _config_default(
            config_entry,
            CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N,
            DEFAULT_STAIR_LIGHT_N,
        ),
        CONF_LOCAL_DOOR_EVENTS_ONLY: _config_default(config_entry, CONF_LOCAL_DOOR_EVENTS_ONLY, False),
        CONF_LOCAL_LIGHT_EVENTS_ONLY: _config_default(config_entry, CONF_LOCAL_LIGHT_EVENTS_ONLY, False),
        CONF_STAIR_LIGHT_ON_TIME: _config_default(config_entry, CONF_STAIR_LIGHT_ON_TIME, 0),
        CONF_DEVICE_ACTIVATIONS: _config_default(
            config_entry,
            CONF_DEVICE_ACTIVATIONS,
            [],
        ),
    }


def reconfigure_connection_schema_from_current(
    config_entry: BticinoC300XConfigEntry,
) -> vol.Schema:
    """Return the reconfigure connection schema using effective entry values."""

    current = current_connection_options(config_entry)
    return _reconfigure_connection_schema(
        current[CONF_AGENT_HOST],
        int(current[CONF_AGENT_PORT]),
        "",
        "",
        current[CONF_CALLBACK_BASE_URL],
    )


def feature_input_defaults(
    user_input: dict[str, Any],
    defaults: dict[str, Any],
) -> dict[str, Any]:
    """Return feature input with hidden display fields preserved when absent."""

    data = dict(user_input)
    for key in OPTIONAL_PAGE_KEYS:
        data.setdefault(key, defaults.get(key, {}))
    for key, default in SNAPSHOT_DEFAULTS.items():
        data.setdefault(key, defaults.get(key, default))
    data.setdefault(CONF_NATIVE_TWO_WAY_AUDIO, defaults.get(CONF_NATIVE_TWO_WAY_AUDIO, False))
    data.setdefault(CONF_SMARTPHONE_RING_HA, defaults.get(CONF_SMARTPHONE_RING_HA, False))
    if CONF_CREATE_HOMEASSISTANT_USER not in data:
        media_was_enabled = bool(defaults.get(CONF_VIDEO_ENABLED, False))
        media_enabled = bool(data.get(CONF_VIDEO_ENABLED, media_was_enabled))
        data[CONF_CREATE_HOMEASSISTANT_USER] = (
            CREATE_HOMEASSISTANT_USER_DEFAULT
            if media_enabled and not media_was_enabled
            else defaults.get(CONF_CREATE_HOMEASSISTANT_USER) is True
        )
    data.setdefault(
        CONF_DEVICE_ACTIVATION_MODE,
        defaults.get(CONF_DEVICE_ACTIVATION_MODE, DEVICE_ACTIVATION_MODE_AUTO),
    )
    data.setdefault(
        CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P,
        defaults.get(CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P, DEFAULT_STAIR_LIGHT_P),
    )
    data.setdefault(
        CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N,
        defaults.get(CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N, DEFAULT_STAIR_LIGHT_N),
    )
    for key in (CONF_LOCAL_DOOR_EVENTS_ONLY, CONF_LOCAL_LIGHT_EVENTS_ONLY):
        data.setdefault(key, defaults.get(key, False))
    data.setdefault(CONF_STAIR_LIGHT_ON_TIME, defaults.get(CONF_STAIR_LIGHT_ON_TIME, 0))
    data.setdefault(
        CONF_DEVICE_ACTIVATIONS,
        defaults.get(CONF_DEVICE_ACTIVATIONS, []),
    )
    data.setdefault(
        CONF_DOOR_AUDIO_LEVEL_DB,
        defaults.get(CONF_DOOR_AUDIO_LEVEL_DB, DEFAULT_DOOR_AUDIO_LEVEL_DB),
    )
    data.setdefault(
        CONF_AUDIO_FINE_GAIN_DB,
        defaults.get(
            CONF_AUDIO_FINE_GAIN_DB,
            DEFAULT_AUDIO_FINE_GAIN_DB,
        ),
    )
    # Kept as saved while the form does not show it.
    data.setdefault(CONF_HUM_FILTER, defaults.get(CONF_HUM_FILTER, DEFAULT_HUM_FILTER))
    data.setdefault(
        CONF_WEBRTC_ICE_POLICY,
        defaults.get(CONF_WEBRTC_ICE_POLICY, DEFAULT_WEBRTC_ICE_POLICY),
    )
    data.setdefault(
        CONF_DEVICE_UI_ENABLED,
        defaults.get(CONF_DEVICE_UI_ENABLED, False),
    )
    if not bool(data.get(CONF_DEVICE_UI_ENABLED, False)):
        return data
    data.setdefault(CONF_ALARM_ENTITY_ID, defaults[CONF_ALARM_ENTITY_ID])
    data.setdefault(CONF_ALARM_PAGE_ENTITY_ID, defaults.get(CONF_ALARM_PAGE_ENTITY_ID, ""))
    data.setdefault(CONF_WEATHER_ENTITY_ID, defaults[CONF_WEATHER_ENTITY_ID])
    data.setdefault(CONF_DASHBOARD_ENTITIES, defaults.get(CONF_DASHBOARD_ENTITIES, []))
    data.setdefault(CONF_DASHBOARD_PAGES, defaults.get(CONF_DASHBOARD_PAGES, []))
    data.setdefault(CONF_DASHBOARD_NAVIGATION, dashboard_navigation(defaults.get(CONF_DASHBOARD_NAVIGATION)))
    data.setdefault(CONF_ENERGY_PAGE, defaults.get(CONF_ENERGY_PAGE, {}))
    data.setdefault(CONF_HA_DASHBOARD_PAGE, defaults.get(CONF_HA_DASHBOARD_PAGE, {}))
    data.setdefault(CONF_DASHBOARD_STATUS_PAGE_ENABLED, defaults.get(CONF_DASHBOARD_STATUS_PAGE_ENABLED, True))
    data.setdefault(
        CONF_DASHBOARD_DYNAMIC_HOMEPAGE,
        defaults.get(
            CONF_DASHBOARD_DYNAMIC_HOMEPAGE,
            DEFAULT_DASHBOARD_DYNAMIC_HOMEPAGE,
        ),
    )
    data.setdefault(
        CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES,
        defaults.get(CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES, {}),
    )
    data.setdefault(CONF_ACTIONS_JSON, _actions_json(defaults[CONF_ACTIONS]))
    data.setdefault(
        CONF_DASHBOARD_PREVENT_RETURN,
        defaults[CONF_DASHBOARD_PREVENT_RETURN],
    )
    return data


def _config_default(
    config_entry: BticinoC300XConfigEntry,
    key: str,
    default: Any,
) -> Any:
    """Return an option override when present, otherwise setup data."""

    return entry_config_value(config_entry, key, default)


def options_menu(config_entry: BticinoC300XConfigEntry) -> list[str]:
    """Return the settings areas the options menu offers.

    General, devices, video, audio, visitor images, the display, speech and
    AI. Video and visitor images show while video and audio are on; Audio
    while it has something to set. The connection is changed with
    Reconfigure. Everything about the display (its patch, pages, tiles and
    Alarmo) is in the Display submenu of config_flow_display_menu.
    """

    video = entry_video_enabled(config_entry)
    menu = ["display" if entry_display_supported(config_entry) else "dashboard_alarm", "features"]
    if video:
        menu.append("video")
    if video or audio_codec_offered(config_entry):
        menu.append("audio")
    menu.extend(["devices", "speech_ai"])
    from .maintenance_policy import maintenance_items

    if maintenance_items(config_entry):
        menu.append("system_maintenance")
    return menu
