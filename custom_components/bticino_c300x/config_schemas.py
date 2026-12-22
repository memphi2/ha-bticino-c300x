"""Reusable config-flow schemas for BTicino C300X."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers import selector
from homeassistant.helpers.selector import SelectOptionDict

from .activation_address import (
    normalize_stair_light_part,
    stair_light_part_or_default,
)
from .camera_media.ha_compat import HA_SUPPORTS_NATIVE_CAMERA_TWO_WAY_AUDIO
from .config_flow_forms import optional_suggested as _optional_suggested
from .config_snapshots import (
    CONF_SNAPSHOT_DELAY,
    CONF_SNAPSHOT_HEIGHT,
    CONF_SNAPSHOT_RETENTION,
    CONF_SNAPSHOT_TIMESTAMP,
    CONF_SNAPSHOT_WIDTH,
    SNAPSHOT_DEFAULTS,
    SNAPSHOT_NUMBER_RANGES,
)
from .const import (
    AUDIO_FINE_GAIN_DB_MAX,
    AUDIO_FINE_GAIN_DB_MIN,
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_AUDIO_FINE_GAIN_DB,
    CONF_CALLBACK_BASE_URL,
    CONF_DEVICE_ACTIVATION_FLOW_ACTION,
    CONF_DEVICE_ACTIVATION_FLOW_TARGET,
    CONF_DEVICE_ACTIVATION_ITEM_ADDRESS,
    CONF_DEVICE_ACTIVATION_ITEM_ID,
    CONF_DEVICE_ACTIVATION_ITEM_NAME,
    CONF_DEVICE_ACTIVATION_ITEM_TYPE,
    CONF_DEVICE_ACTIVATION_MODE,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N,
    CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P,
    CONF_DOOR_AUDIO_LEVEL_DB,
    CONF_HUM_FILTER,
    CONF_LOCAL_DOOR_EVENTS_ONLY,
    CONF_LOCAL_LIGHT_EVENTS_ONLY,
    CONF_MAINTENANCE_TOKEN,
    CONF_NATIVE_TWO_WAY_AUDIO,
    CONF_ROTATE_SHARED_SECRET,
    CONF_SMARTPHONE_RING_HA,
    CONF_STAIR_LIGHT_ON_TIME,
    CONF_VIDEO_ENABLED,
    CONF_WEBRTC_ICE_POLICY,
    DEFAULT_AUDIO_FINE_GAIN_DB,
    DEFAULT_DOOR_AUDIO_LEVEL_DB,
    DEFAULT_STAIR_LIGHT_N,
    DEFAULT_STAIR_LIGHT_P,
    DEFAULT_WEBRTC_ICE_POLICY,
    DEVICE_ACTIVATION_FLOW_ACTION_ADD,
    DEVICE_ACTIVATION_FLOW_ACTION_DONE,
    DEVICE_ACTIVATION_FLOW_ACTION_EDIT,
    DEVICE_ACTIVATION_FLOW_ACTION_REMOVE,
    DEVICE_ACTIVATION_MODE_AUTO,
    DEVICE_ACTIVATION_MODES,
    DOOR_AUDIO_LEVELS_DB,
    HUM_FILTERS,
    WEBRTC_ICE_POLICIES,
)
from .schema_compat import vol
from .stair_light import MAX_STAIR_LIGHT_ON_TIME, stair_light_seconds

_ACTIVATION_ITEM_EXAMPLES = {
    CONF_DEVICE_ACTIVATION_ITEM_ID: "front_gate",
    CONF_DEVICE_ACTIVATION_ITEM_NAME: "Front gate",
    CONF_DEVICE_ACTIVATION_ITEM_ADDRESS: "10",
}


def setup_features_schema(
    default_video_enabled: bool,
    *,
    default_smartphone_ring_ha: bool = False,
    default_door_audio_level_db: int = DEFAULT_DOOR_AUDIO_LEVEL_DB,
    default_audio_fine_gain_db: int = DEFAULT_AUDIO_FINE_GAIN_DB,
    default_native_two_way_audio: bool = False,
) -> vol.Schema:
    """Return the initial setup feature schema."""

    return _media_feature_schema(
        default_video_enabled=default_video_enabled,
        default_smartphone_ring_ha=default_smartphone_ring_ha,
        default_door_audio_level_db=default_door_audio_level_db,
        default_audio_fine_gain_db=default_audio_fine_gain_db,
        default_native_two_way_audio=default_native_two_way_audio,
    )


def reconfigure_connection_schema(
    default_agent_host: str,
    default_agent_port: int,
    default_agent_token: str,
    default_maintenance_token: str,
    default_callback_base_url: str,
) -> vol.Schema:
    """Return the reconfigure connection schema."""

    return vol.Schema(
        {
            vol.Required(CONF_AGENT_HOST, default=default_agent_host): str,
            vol.Optional(CONF_AGENT_PORT, default=default_agent_port): int,
            vol.Optional(CONF_AGENT_TOKEN, default=default_agent_token): str,
            vol.Optional(
                CONF_MAINTENANCE_TOKEN,
                default=default_maintenance_token,
            ): str,
            _optional_suggested(
                CONF_CALLBACK_BASE_URL,
                default_callback_base_url,
            ): str,
            vol.Optional(CONF_ROTATE_SHARED_SECRET, default=False): bool,
        }
    )


def event_filters_schema(data: dict[str, Any]) -> vol.Schema:
    return vol.Schema({
        vol.Optional(CONF_LOCAL_DOOR_EVENTS_ONLY, default=data.get(CONF_LOCAL_DOOR_EVENTS_ONLY) is True): bool,
        vol.Optional(CONF_LOCAL_LIGHT_EVENTS_ONLY, default=data.get(CONF_LOCAL_LIGHT_EVENTS_ONLY) is True): bool,
    })


def devices_schema(data: dict[str, Any], *, overview: bool = False) -> vol.Schema:
    if overview:
        return vol.Schema({
            vol.Required("inventory_action", default="done"): _translated_select("inventory_action", ["done", "refresh"]),
        })
    return vol.Schema({
        **event_filters_schema(data).schema,
        vol.Required("inventory_action", default="stair_light"):
            _translated_select("inventory_action", ["stair_light", "manual", "refresh", "done"]),
    })


def stair_light_schema(feature_data: dict[str, Any], *, new_address: bool = False) -> vol.Schema:
    mode = _device_activation_mode_default(feature_data.get(CONF_DEVICE_ACTIVATION_MODE))
    fields: dict[Any, Any] = {
        vol.Required(CONF_DEVICE_ACTIVATION_MODE, default=mode): _device_activation_mode_selector(),
        vol.Optional(
            CONF_STAIR_LIGHT_ON_TIME,
            default=stair_light_seconds(feature_data.get(CONF_STAIR_LIGHT_ON_TIME)) or 0,
        ): selector.NumberSelector(
            selector.NumberSelectorConfig(
                min=0, max=MAX_STAIR_LIGHT_ON_TIME, step=1,
                unit_of_measurement="s", mode=selector.NumberSelectorMode.BOX,
            )
        ),
    }
    if mode == "manual":
        for key, default in ((CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P, DEFAULT_STAIR_LIGHT_P),
                             (CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N, DEFAULT_STAIR_LIGHT_N)):
            # Switching from automatic is not evidence for either address part.
            field = vol.Required(key) if new_address else vol.Required(
                key, default=stair_light_part_or_default(feature_data.get(key), default=default))
            fields[field] = str
    return vol.Schema(fields)


def device_activation_manage_schema(items: list[dict[str, Any]]) -> vol.Schema:
    """Only manually configured items can be selected for editing or removal."""

    fields: dict[Any, Any] = {
        vol.Required(CONF_DEVICE_ACTIVATION_FLOW_ACTION, default=DEVICE_ACTIVATION_FLOW_ACTION_DONE):
            _device_activation_action_selector(has_items=bool(items)),
    }
    if items:
        fields[
            vol.Optional(
                CONF_DEVICE_ACTIVATION_FLOW_TARGET,
                default=str(items[0].get("id", "")),
            )
        ] = _device_activation_target_selector(items)
    return vol.Schema(fields)


def device_activation_item_schema(
    item: dict[str, Any] | None = None,
) -> vol.Schema:
    """Return the schema for one configured activation."""

    item = item or {}
    is_new = not item
    return vol.Schema(
        {
            _activation_item_required(
                CONF_DEVICE_ACTIVATION_ITEM_ID,
                str(item.get("id") or ""),
                is_new=is_new,
            ): str,
            _activation_item_required(
                CONF_DEVICE_ACTIVATION_ITEM_NAME,
                str(item.get("name") or ""),
                is_new=is_new,
            ): str,
            vol.Required(
                CONF_DEVICE_ACTIVATION_ITEM_TYPE,
                default=str(item.get("type") or "lock"),
            ): _device_activation_type_selector(),
            _activation_item_required(
                CONF_DEVICE_ACTIVATION_ITEM_ADDRESS,
                str(item.get("address") or ""),
                is_new=is_new,
            ): str,
        }
    )


def entry_features_schema(
    default_video_enabled: bool,
    *,
    default_smartphone_ring_ha: bool | None = False,
    default_door_audio_level_db: int = DEFAULT_DOOR_AUDIO_LEVEL_DB,
    default_audio_fine_gain_db: int = DEFAULT_AUDIO_FINE_GAIN_DB,
    default_webrtc_ice_policy: str = DEFAULT_WEBRTC_ICE_POLICY,
    default_native_two_way_audio: bool = False,
    default_hum_filter: str | None = None,
    hum_filters: tuple[str, ...] = HUM_FILTERS,
) -> vol.Schema:
    """Return the feature schema of the options; no hum filter while it is None."""

    return _media_feature_schema(
        default_video_enabled=default_video_enabled,
        default_smartphone_ring_ha=default_smartphone_ring_ha,
        default_door_audio_level_db=default_door_audio_level_db,
        default_audio_fine_gain_db=default_audio_fine_gain_db,
        default_webrtc_ice_policy=default_webrtc_ice_policy,
        default_native_two_way_audio=default_native_two_way_audio,
        default_hum_filter=default_hum_filter,
        hum_filters=hum_filters,
    )


def stair_light_p(value: Any) -> str:
    """Validate the P value for the firmware stair light address."""

    return normalize_stair_light_part(value, default=DEFAULT_STAIR_LIGHT_P)


def stair_light_n(value: Any) -> str:
    """Validate the N value for the firmware stair light address."""

    return normalize_stair_light_part(value, default=DEFAULT_STAIR_LIGHT_N)


def door_audio_level_selector() -> Any:
    """Return the door level dropdown: stock, +3, +6, +9 or +12 dB."""

    return _translated_select("door_audio_level", [str(level) for level in DOOR_AUDIO_LEVELS_DB])


def hum_filter_selector(hum_filters: tuple[str, ...] = HUM_FILTERS) -> Any:
    """Return the hum filter dropdown with the filters the station has."""

    return _translated_select(CONF_HUM_FILTER, list(hum_filters))


def audio_fine_gain_selector() -> Any:
    """Return the fine adjustment slider in whole dB."""
    return selector.NumberSelector(
        selector.NumberSelectorConfig(
            min=AUDIO_FINE_GAIN_DB_MIN,
            max=AUDIO_FINE_GAIN_DB_MAX,
            step=1,
            mode=selector.NumberSelectorMode.SLIDER,
            unit_of_measurement="dB",
        )
    )


def _translated_select(translation_key: str, options: list[str]) -> Any:
    """Return a dropdown whose choices the frontend translates."""

    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=options,
            translation_key=translation_key,
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


def _device_activation_action_selector(*, has_items: bool) -> Any:
    options = [DEVICE_ACTIVATION_FLOW_ACTION_DONE, DEVICE_ACTIVATION_FLOW_ACTION_ADD]
    if has_items:
        options += [DEVICE_ACTIVATION_FLOW_ACTION_EDIT, DEVICE_ACTIVATION_FLOW_ACTION_REMOVE]
    return _translated_select("device_activation_flow_action", options)


def _device_activation_target_selector(items: list[dict[str, Any]]) -> Any:
    options = [
        SelectOptionDict(value=str(item.get("id") or ""), label=f"{item.get('name') or item.get('id')} ({item.get('id')})")
        for item in items
        if item.get("id")
    ]
    return selector.SelectSelector(
        selector.SelectSelectorConfig(
            options=options,
            mode=selector.SelectSelectorMode.DROPDOWN,
        )
    )


def _device_activation_type_selector() -> Any:
    return _translated_select("device_activation_item_type", ["lock", "actuator", "stair_light"])


def _device_activation_mode_default(value: Any) -> str:
    mode = str(value or DEVICE_ACTIVATION_MODE_AUTO).strip()
    if mode not in DEVICE_ACTIVATION_MODES:
        return DEVICE_ACTIVATION_MODE_AUTO
    return mode


def _device_activation_mode_selector() -> Any:
    return _translated_select("device_activation_mode", ["automatic", "manual"])


def _activation_item_required(
    key: str,
    default: str,
    *,
    is_new: bool,
) -> vol.Required:
    if not is_new:
        return vol.Required(key, default=default)
    suggested_value = _ACTIVATION_ITEM_EXAMPLES.get(key)
    if suggested_value in (None, ""):
        return vol.Required(key, default=default)
    return vol.Required(
        key,
        default=default,
        description={"suggested_value": suggested_value},
    )


def webrtc_ice_policy_selector() -> Any:
    """Return the WebRTC ICE candidate filter choice."""

    return _translated_select("webrtc_ice_policy", list(WEBRTC_ICE_POLICIES))


def snapshot_schema(defaults: dict[str, Any] | None = None) -> vol.Schema:
    """Return the visitor image fields of the wizards' and the settings' step."""

    snapshots = {**SNAPSHOT_DEFAULTS, **(defaults or {})}
    fields: dict[Any, Any] = {}
    for key, unit in (
        (CONF_SNAPSHOT_WIDTH, "px"),
        (CONF_SNAPSHOT_HEIGHT, "px"),
        (CONF_SNAPSHOT_DELAY, "s"),
        (CONF_SNAPSHOT_RETENTION, "d"),
    ):
        minimum, maximum = SNAPSHOT_NUMBER_RANGES[key]
        fields[vol.Optional(key, default=snapshots[key])] = selector.NumberSelector(
            selector.NumberSelectorConfig(min=minimum, max=maximum, step=1, unit_of_measurement=unit, mode=selector.NumberSelectorMode.BOX)
        )
    fields[
        vol.Optional(CONF_SNAPSHOT_TIMESTAMP, default=snapshots[CONF_SNAPSHOT_TIMESTAMP])
    ] = bool
    return vol.Schema(fields)


def _media_feature_schema(
    *,
    default_video_enabled: bool,
    default_smartphone_ring_ha: bool | None,
    default_door_audio_level_db: int,
    default_audio_fine_gain_db: int,
    default_webrtc_ice_policy: str = DEFAULT_WEBRTC_ICE_POLICY,
    default_native_two_way_audio: bool = False,
    default_hum_filter: str | None = None,
    hum_filters: tuple[str, ...] = HUM_FILTERS,
) -> vol.Schema:
    fields: dict[Any, Any] = {
        vol.Optional(CONF_VIDEO_ENABLED, default=default_video_enabled): bool,
    }
    if default_video_enabled:
        if HA_SUPPORTS_NATIVE_CAMERA_TWO_WAY_AUDIO:
            fields[
                vol.Optional(CONF_NATIVE_TWO_WAY_AUDIO, default=default_native_two_way_audio)
            ] = bool
        if default_smartphone_ring_ha is not None:
            fields[vol.Optional(CONF_SMARTPHONE_RING_HA, default=default_smartphone_ring_ha)] = bool
        fields[
            vol.Optional(
                CONF_DOOR_AUDIO_LEVEL_DB,
                default=str(default_door_audio_level_db),
            )
        ] = door_audio_level_selector()
        fields[
            vol.Optional(
                CONF_AUDIO_FINE_GAIN_DB,
                default=default_audio_fine_gain_db,
            )
        ] = audio_fine_gain_selector()
        if default_hum_filter is not None:
            fields[vol.Optional(CONF_HUM_FILTER, default=default_hum_filter)] = hum_filter_selector(hum_filters)
        fields[
            vol.Optional(
                CONF_WEBRTC_ICE_POLICY,
                default=default_webrtc_ice_policy,
            )
        ] = webrtc_ice_policy_selector()
    return vol.Schema(fields)
