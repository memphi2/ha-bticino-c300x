"""A C300X keeps every text it had; a C100X reads its own model name.

The texts name the model through ``{model}``. Rendered for a C300X, every text
of release 2.10.0 must stay byte-identical; the pinned digests were taken from
the translations of f4f75ea3. What was added or changed since is listed here.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant import config_entries
from homeassistant.exceptions import ServiceValidationError

from custom_components.bticino_c300x.config_flow import (
    BticinoC300XConfigFlow,
    BticinoC300XOptionsFlow,
)
from custom_components.bticino_c300x.model_names import EITHER

INTEGRATION = Path(__file__).resolve().parents[1] / "custom_components" / "bticino_c300x"
LANGUAGES = {
    "base": INTEGRATION / "strings.json",
    **{lang: INTEGRATION / "translations" / f"{lang}.json" for lang in ("en", "de", "it", "fr")},
}
ALL_LANGUAGES = {**LANGUAGES, "es": INTEGRATION / "translations" / "es.json"}


def _leaves(value: object, path: tuple[str, ...] = ()) -> dict[tuple[str, ...], str]:
    if isinstance(value, str):
        return {path: value}
    found: dict[tuple[str, ...], str] = {}
    if isinstance(value, dict):
        for key, child in value.items():
            found.update(_leaves(child, (*path, key)))
    return found


def _load(lang: str) -> dict:
    return json.loads(ALL_LANGUAGES[lang].read_text(encoding="utf-8"))


def text(lang: str, *path: str, model: str) -> str:
    value: object = _load(lang)
    for key in path:
        value = value[key]  # type: ignore[index]
    assert isinstance(value, str)
    return value.replace("{model}", model)


# Texts a C300X reads that 2.10.0 did not have. The C100X twins ("..._c100x")
# are not his and need no entry here.
ADDED_SINCE_2_10_0 = frozenset({
    # A camera tile's live stream address for the station display (3.2.0).
    "selector/tile_field/options/live",
    *(f"{flow}/error/{key}" for flow in ("config", "options")
      for key in ("invalid_live_camera_address", "too_many_live_cameras")),
    # Page 0, the HA dashboard page: a dashboard streamed onto the station display (3.3.0).
    "options/step/dashboard_page_list/menu_options/ha_dashboard_page",
    "options/step/dashboard_page_list/menu_option_descriptions/ha_dashboard_page",
    # Its form, typed or filled in from the renderer app.
    *(f"options/step/{step}/{text}" for step in ("ha_dashboard_page", "ha_dashboard_page_renderer")
      for text in ("title", "description", *(f"{kind}/{field}" for kind in ("data", "data_description")
                                             for field in ("enabled", "stream_url", "still_url", "touch_url")))),
    *(f"{flow}/error/too_many_live_streams" for flow in ("config", "options")),
    *(f"options/error/{key}" for key in (
        "invalid_dashboard_still_address", "invalid_dashboard_touch_address", "ha_dashboard_address_missing",
        "dashboard_pair_failed", "dashboard_touch_unmanaged", "dashboard_touch_credential",
        "dashboard_touch_assigned", "dashboard_touch_update")),
    "entity/sensor/wifi_link_rate/name",
    "entity/sensor/wifi_signal/name",
    "entity/switch/wifi_power_save/name",
    "exceptions/wifi_power_save_pending/message",
    "exceptions/wifi_power_save_failed/message",
    "config/error/setup_video_quality_changed",
    "config/error/setup_video_quality_failed",
    "config/step/user_video_quality/data/use_recommended_high",
    "config/step/user_video_quality/data/use_recommended_low",
    "config/step/user_video_quality/description",
    "config/step/user_video_quality/title",
    # Video resolution: High or Low for live views and doorbell calls (3.1.0).
    "options/step/video_resolution/data/doorbell_calls",
    "options/step/video_resolution/data/live_view",
    "options/step/video_resolution/data_description/doorbell_calls",
    "options/step/video_resolution/data_description/live_view",
    "options/step/video_resolution/description",
    "options/step/video_resolution/title",
    "options/step/video_audio/menu_option_descriptions/video_resolution",
    "options/step/video_audio/menu_options/video_resolution",
    "selector/video_resolution/options/high",
    "selector/video_resolution/options/low",
    "options/step/video_audio/description",
    "options/step/video_audio/menu_option_descriptions/init",
    "options/step/camera_quality_low/data_description/size",
    "options/step/camera_quality_low/data_description/bitrate_kbps",
    "options/step/camera_quality_low/data_description/fps",
    "options/step/camera_quality_high/data/bitrate_kbps",
    "options/step/camera_quality_high/data/fps",
    "options/step/camera_quality_high/data/size",
    "options/step/camera_quality_high/data/use_recommended_snapshot_size",
    "options/step/camera_quality_high/data_description/bitrate_kbps",
    "options/step/camera_quality_high/data_description/fps",
    "options/step/camera_quality_high/data_description/size",
    "options/step/camera_quality_high/data_description/use_recommended_snapshot_size",
    "options/step/camera_quality_high/description",
    "options/step/camera_quality_high/title",
    "options/step/init/menu_option_descriptions/video_audio",
    "options/step/init/menu_options/video_audio",
    "options/step/init_c100x/menu_option_descriptions/video_audio",
    "options/step/init_c100x/menu_options/video_audio",
    "options/step/video_audio/menu_option_descriptions/camera_quality",
    "options/step/video_audio/menu_option_descriptions/camera_quality_high",
    "options/step/video_audio/menu_option_descriptions/camera_quality_low",
    "options/step/video_audio/menu_option_descriptions/features",
    "options/step/video_audio/menu_option_descriptions/visitor_snapshot",
    "options/step/video_audio/menu_options/camera_quality",
    "options/step/video_audio/menu_options/camera_quality_high",
    "options/step/video_audio/menu_options/camera_quality_low",
    "options/step/video_audio/menu_options/features",
    "options/step/video_audio/menu_options/init",
    "options/step/video_audio/menu_options/visitor_snapshot",
    "options/step/video_audio/title",
    "options/step/camera_quality_low/title",
    "options/step/camera_quality_low/description",
    "options/step/camera_quality_low/data/size",
    "options/step/camera_quality_low/data/bitrate_kbps",
    "options/step/camera_quality_low/data/fps",
    "entity/sensor/bus_address/name",
    "selector/inventory_text/options/bus_address",
    "selector/inventory_text/options/default_assumed",
    "selector/inventory_text/options/default_reported",
    "selector/inventory_text/options/discovery_hint",
    "selector/inventory_text/options/missing",
    "selector/inventory_text/options/unit_id",
    "selector/inventory_text/options/video_supported",
    "selector/inventory_text/options/video_unconfirmed",
    "selector/inventory_text/options/video_unsupported",
    "config/step/manual_functions/data_description/device_activation_flow_action",
    "config/step/manual_functions/data_description/device_activation_flow_target",
    "config/step/stair_light_settings/data_description/device_activation_stair_light_n",
    "config/step/stair_light_settings/data_description/device_activation_stair_light_p",
    "config/step/user_device_activations/data_description/inventory_action",
    "config/step/reconfigure_device_activations/data_description/inventory_action",
    "options/step/manual_functions/data_description/device_activation_flow_action",
    "options/step/manual_functions/data_description/device_activation_flow_target",
    "options/step/stair_light_settings/data_description/device_activation_stair_light_n",
    "options/step/stair_light_settings/data_description/device_activation_stair_light_p",
    "options/step/device_activations/data_description/inventory_action",
    # Devices and functions: the inventory, manual editor and stair light have separate steps.
    "config/step/manual_function/data/device_activation_item_address",
    "config/step/manual_function/data/device_activation_item_id",
    "config/step/manual_function/data/device_activation_item_name",
    "config/step/manual_function/data/device_activation_item_type",
    "config/step/manual_function/data_description/device_activation_item_address",
    "config/step/manual_function/data_description/device_activation_item_id",
    "config/step/manual_function/data_description/device_activation_item_name",
    "config/step/manual_function/data_description/device_activation_item_type",
    "config/step/manual_function/description",
    "config/step/manual_function/title",
    "config/step/manual_functions/data/device_activation_flow_action",
    "config/step/manual_functions/data/device_activation_flow_target",
    "config/step/manual_functions/description",
    "config/step/manual_functions/title",
    "config/step/reconfigure_device_activations/data/inventory_action",
    "config/step/stair_light_settings/data/device_activation_mode",
    "config/step/stair_light_settings/data/device_activation_stair_light_n",
    "config/step/stair_light_settings/data/device_activation_stair_light_p",
    "config/step/stair_light_settings/data/stair_light_on_time",
    "config/step/stair_light_settings/data_description/device_activation_mode",
    "config/step/stair_light_settings/data_description/stair_light_on_time",
    "config/step/stair_light_settings/description",
    "config/step/stair_light_settings/title",
    "config/step/user_device_activations/data/inventory_action",
    "options/step/device_activations/data/inventory_action",
    "options/step/init_c100x/menu_option_descriptions/device_activations",
    "options/step/init_c100x/menu_options/device_activations",
    "options/step/manual_function/data/device_activation_item_address",
    "options/step/manual_function/data/device_activation_item_id",
    "options/step/manual_function/data/device_activation_item_name",
    "options/step/manual_function/data/device_activation_item_type",
    "options/step/manual_function/data_description/device_activation_item_address",
    "options/step/manual_function/data_description/device_activation_item_id",
    "options/step/manual_function/data_description/device_activation_item_name",
    "options/step/manual_function/data_description/device_activation_item_type",
    "options/step/manual_function/description",
    "options/step/manual_function/title",
    "options/step/manual_functions/data/device_activation_flow_action",
    "options/step/manual_functions/data/device_activation_flow_target",
    "options/step/manual_functions/description",
    "options/step/manual_functions/title",
    "options/step/stair_light_settings/data/device_activation_mode",
    "options/step/stair_light_settings/data/device_activation_stair_light_n",
    "options/step/stair_light_settings/data/device_activation_stair_light_p",
    "options/step/stair_light_settings/data/stair_light_on_time",
    "options/step/stair_light_settings/data_description/device_activation_mode",
    "options/step/stair_light_settings/data_description/stair_light_on_time",
    "options/step/stair_light_settings/description",
    "options/step/stair_light_settings/title",
    "selector/inventory_action/options/done",
    "selector/inventory_action/options/manual",
    "selector/inventory_action/options/refresh",
    "selector/inventory_action/options/stair_light",
    "selector/inventory_text/options/actuator",
    "selector/inventory_text/options/empty",
    "selector/inventory_text/options/external_intercom",
    "selector/inventory_text/options/internal_intercom",
    "selector/inventory_text/options/ip_camera",
    "selector/inventory_text/options/lock",
    "selector/inventory_text/options/no_address",
    "selector/inventory_text/options/no_manual",
    "selector/inventory_text/options/air_conditioner",
    "selector/inventory_text/options/air_handling_unit",
    "selector/inventory_text/options/underfloor_heating",
    "selector/inventory_text/options/variable_air_volume",
    "selector/inventory_text/options/up_down_automation",
    "selector/inventory_text/options/open_close_automation",
    "selector/inventory_text/options/stop_and_go",
    "selector/inventory_text/options/stop_and_go_plus",
    "selector/inventory_text/options/stop_and_go_btest",
    "selector/inventory_text/options/water_meter",
    "selector/inventory_text/options/gas_meter",
    "selector/inventory_text/options/hot_water_meter",
    "selector/inventory_text/options/heating_cooling_meter",
    "selector/inventory_text/options/custom_meter",
    "selector/inventory_text/options/firmware_class",
    "selector/inventory_text/options/firmware_variant",
    "selector/inventory_text/options/truncated",
    "selector/inventory_text/options/station_address",
    "selector/inventory_text/options/light",
    "selector/inventory_text/options/light_group",
    "selector/inventory_text/options/dimmer",
    "selector/inventory_text/options/dimmer_100",
    "selector/inventory_text/options/automation",
    "selector/inventory_text/options/automation_group",
    "selector/inventory_text/options/contact",
    "selector/inventory_text/options/scenario_module",
    "selector/inventory_text/options/scheduled_scenario",
    "selector/inventory_text/options/alarm_zone",
    "selector/inventory_text/options/alarm_scenario",
    "selector/inventory_text/options/alarm_auxiliary",
    "selector/inventory_text/options/gateway",
    "selector/inventory_text/options/amplifier",
    "selector/inventory_text/options/amplifier_group",
    "selector/inventory_text/options/power_amplifier",
    "selector/inventory_text/options/radio_source",
    "selector/inventory_text/options/auxiliary_source",
    "selector/inventory_text/options/multimedia_source",
    "selector/inventory_text/options/energy_meter",
    "selector/inventory_text/options/load_control",
    "selector/inventory_text/options/load_monitor",
    "selector/inventory_text/options/circuit_breaker",
    "selector/inventory_text/options/thermostat",
    "selector/inventory_text/options/temperature_probe",
    "selector/inventory_text/options/hvac",
    "selector/inventory_text/options/hvac_command",
    "selector/inventory_text/options/hvac_scenario",
    "selector/inventory_text/options/media_link",
    "selector/inventory_text/options/no_individual_address",
    "selector/inventory_text/options/pager",
    "selector/inventory_text/options/general_intercom",
    "selector/inventory_text/options/switchboard",
    "selector/inventory_text/options/connected_lock",
    "selector/inventory_text/options/observed_unavailable",
    "selector/inventory_text/options/generic",
    "selector/inventory_text/options/scenario",
    "selector/inventory_text/options/not_seen",
    "selector/inventory_text/options/outdoor_unit",
    "selector/inventory_text/options/partial",
    "selector/inventory_text/options/stair_light",
    "selector/inventory_text/options/tvcc",
    "selector/inventory_text/options/unavailable",
    "selector/inventory_text/options/unnamed",
    "selector/inventory_text/options/vde_camera",
    "exceptions/invalid_call_door/message",
    "issues/frontend_card_setup_hint/fix_flow/step/confirm/data/include_unit_cards",
    "services/list_video_sources/description",
    "services/list_video_sources/name",
    "services/unlock_call/description",
    "services/unlock_call/fields/call_id/name",
    "services/unlock_call/fields/entity_id/name",
    "services/unlock_call/fields/unit/name",
    "services/unlock_call/name",
    "config/error/invalid_stair_light_on_time",
    "entity/event/stair_light/state_attributes/event_type/state/deactivated",
    "options/error/invalid_stair_light_on_time",
    "config/abort/model_mismatch",
    "config/abort/reauth_another_station",
    "config/abort/reinstall_entry_updated",
    "config/abort/station_entry_updated",
    "config/abort/unsupported_display",
    "config/error/c100x_confirmation_required",
    "config/error/c3x2_not_supported",
    "config/error/device_model_incompatible",
    "config/error/firewall_hook_changed",
    "config/error/installer_firewall_hook_unsupported",
    "config/error/invalid_ssh_key",
    "config/error/not_a_bticino_station",
    "config/error/ssh_password_login_disabled",
    "config/error/ssh_unreachable",
    "config/error/ssh_user_not_root",
    "config/step/agent_auth/data/reinstall_agent",
    "config/step/agent_auth/data_description/reinstall_agent",
    "config/step/bootstrap_install/data/bootstrap_ssh_key",
    "config/step/bootstrap_install/data/bootstrap_ssh_key_passphrase",
    "config/step/bootstrap_install/data_description/bootstrap_ssh_key",
    "config/step/c100x_experimental/data/c100x_experimental",
    "config/step/c100x_experimental/description",
    "config/step/c100x_experimental/title",
    "config/step/reauth_confirm/data/reinstall_agent",
    "config/step/reauth_confirm/data_description/reinstall_agent",
    "config/step/reauth_reinstall/data/bootstrap_ssh_key",
    "config/step/reauth_reinstall/data/bootstrap_ssh_key_passphrase",
    "config/step/reauth_reinstall/data/bootstrap_ssh_password",
    "config/step/reauth_reinstall/data/bootstrap_ssh_username",
    "config/step/reauth_reinstall/data_description/bootstrap_ssh_key",
    "config/step/reauth_reinstall/description",
    "config/step/reauth_reinstall/title",
    "device/outdoor_unit/name",
    "entity/button/activate_display_pages/name",
    "entity/button/door/name",
    "entity/button/restore_display_pages/name",
    "entity/camera/unit_camera/name",
    "entity/event/door/name",
    "entity/event/door/state_attributes/event_type/state/opened",
    "entity/event/ring/name",
    "entity/event/ring/state_attributes/event_type/state/ring",
    "entity/event/floor_bell/name",
    "entity/event/floor_bell/state_attributes/event_type/state/ring",
    "entity/event/stair_light/name",
    "entity/event/stair_light/state_attributes/event_type/state/activated",
    "entity/sensor/call/name",
    "entity/sensor/call/state/answered",
    "entity/sensor/call/state/idle",
    "entity/sensor/call/state/ringing",
    "entity/sensor/call/state/viewing",
    "entity/switch/save_images/name",
    "entity/switch/maintenance_ssh/state_attributes/managed_by/name",
    "entity/switch/maintenance_ssh/state_attributes/ssh_state/name",
    "entity/switch/maintenance_ssh/state_attributes/ssh_state/state/managed_externally",
    "entity/switch/maintenance_ssh/state_attributes/ssh_state/state/running",
    "entity/switch/maintenance_ssh/state_attributes/ssh_state/state/stopped",
    "exceptions/call_not_current/message",
    "exceptions/call_unit_pending/message",
    "exceptions/ssh_managed_externally/message",
    "exceptions/target_ambiguous/message",
    "exceptions/target_unsupported/message",
    "exceptions/unit_video_unsupported/message",
    "exceptions/unknown_unit/message",
    "exceptions/view_unit_retry_wait/message",
    "issues/dashboard_touch_repair_required/description",
    "issues/dashboard_touch_repair_required/title",
    "issues/c100x_display_boot_check_failed/description",
    "issues/c100x_display_boot_check_failed/title",
    "issues/c100x_display_rolled_back/description",
    "issues/c100x_display_rolled_back/title",
    "issues/device_agent_update_required/fix_flow/error/firewall_hook_changed",
    "issues/device_agent_update_required/fix_flow/error/invalid_ssh_key",
    "issues/device_agent_update_required/fix_flow/error/c3x2_not_supported",
    "issues/device_agent_update_required/fix_flow/error/not_a_bticino_station",
    "issues/device_agent_update_required/fix_flow/error/ssh_password_login_disabled",
    "issues/device_agent_update_required/fix_flow/error/ssh_unreachable",
    "issues/device_agent_update_required/fix_flow/error/ssh_user_not_root",
    "issues/device_agent_update_required/fix_flow/error/wrong_device",
    "issues/device_agent_update_required/fix_flow/step/ssh_install/data/bootstrap_ssh_key",
    "issues/device_agent_update_required/fix_flow/step/ssh_install/data/bootstrap_ssh_key_passphrase",
    "issues/outdoor_units_breaking_change/description",
    "issues/outdoor_units_breaking_change/title",
    "issues/view_unit_no_answer/description",
    "issues/view_unit_no_answer/title",
    "options/abort/unsupported_display",
    "options/step/init/menu_option_descriptions/dashboard_alarm",
    "options/step/init/menu_options/dashboard_alarm",
    # Door level and fine adjustment replace the two audio gains.
    "config/error/invalid_audio_level",
    "config/step/reconfigure_features/data/audio_fine_gain_db",
    "config/step/reconfigure_features/data/door_audio_level_db",
    "config/step/reconfigure_features/data_description/audio_fine_gain_db",
    "config/step/reconfigure_features/data_description/door_audio_level_db",
    "config/step/user_features/data/audio_fine_gain_db",
    "config/step/user_features/data/door_audio_level_db",
    "config/step/user_features/data_description/audio_fine_gain_db",
    "config/step/user_features/data_description/door_audio_level_db",
    "options/error/invalid_audio_level",
    "options/step/features/data/audio_fine_gain_db",
    "options/step/features/data/door_audio_level_db",
    "options/step/features/data_description/audio_fine_gain_db",
    "options/step/features/data_description/door_audio_level_db",
    "selector/door_audio_level/options/0",
    "selector/door_audio_level/options/12",
    "selector/door_audio_level/options/3",
    "selector/door_audio_level/options/6",
    "selector/door_audio_level/options/9",
    # The activation type "light" is now "actuator" (3.1.0).
    "selector/device_activation_item_type/options/actuator",
    # The door contact of an outdoor unit (3.1.0).
    "entity/binary_sensor/door_contact/name",
    # The station's own call state (3.1.0).
    "entity/sensor/station_call_state/name",
    "entity/sensor/station_call_state/state/answering_machine",
    "entity/sensor/station_call_state/state/conversation",
    "entity/sensor/station_call_state/state/greeting",
    "entity/sensor/station_call_state/state/idle",
    "entity/sensor/station_call_state/state/recording",
    "entity/sensor/station_call_state/state/ringing",
    "entity/sensor/station_call_state/state/setup",
    "entity/sensor/station_call_state/state/viewing",
    "entity/sensor/station_call_state/state/waiting",
    # A new installation on firmware 1.7.x/2.0.2 restarts once for PCMU (3.1.0).
    "config/create_entry/pcmu_restart",
    # Home Assistant has no leg of a ring only the station rings (3.1.0).
    "exceptions/ring_call_not_active/message",
    # Why a ring analysis does not open a door with a recording (3.1.0).
    "exceptions/ring_capture_unit_unproven/message",
    "exceptions/ring_capture_other_unit/message",
    "exceptions/ring_capture_unit_unknown/message",
    # A station item its archive names nowhere is named by type and address (3.1.0).
    "entity/button/activation_actuator/name",
    "entity/button/activation_lock/name",
    "entity/button/activation_stair_light/name",
    # The station does not trust HA's certificate of an https callback.
    "issues/callback_certificate_untrusted/description",
    "issues/callback_certificate_untrusted/title",
    # HA answers only on https: no http advice, and no address by IP.
    "issues/callback_certificate_untrusted_https_only/description",
    "issues/callback_certificate_untrusted_https_only/title",
    "issues/callback_address_unavailable/description",
    "issues/callback_address_unavailable/title",
    # An https callback that reached no server (name, connection, timeout).
    "issues/callback_https_unreachable/description",
    "issues/callback_https_unreachable/title",
    # The station's audio codec is a setting under Video and audio (3.1.0).
    "options/step/video_audio/menu_options/audio_codec",
    "options/step/video_audio/menu_option_descriptions/audio_codec",
    "options/step/audio_codec/title",
    "options/step/audio_codec/description",
    "options/step/audio_codec/data/audio_codec",
    "options/step/audio_codec/data_description/audio_codec",
    "options/error/audio_codec_failed",
    "options/error/audio_codec_busy",
    "options/error/audio_codec_blocked",
    "options/error/audio_codec_write_failed",
    "options/error/maintenance_key_rejected",
    "options/error/access_key_rejected",
    "options/error/audio_codec_unsupported",
    "options/error/audio_codec_restart_pending",
    "selector/audio_codec/options/speex",
    "selector/audio_codec/options/pcmu",
    # A setup that installs the agent for the entry at its address ended
    # before any write (3.1.0).
    "config/abort/address_of_another_station",
    "config/abort/reinstall_ssh_unreachable",
    "config/abort/reinstall_station_unreadable",
    "config/error/reinstall_identity_unavailable",
    # The entry that setup installs for was removed while it ran (3.1.0).
    "config/abort/reinstall_entry_removed",
    # The agent_missing form of a setup at the address of an entry names that entry (3.1.0).
    "config/step/agent_missing_entry/data/bootstrap_install_agent",
    "config/step/agent_missing_entry/description",
    "config/step/agent_missing_entry/title",
    # A call routing another tool replaced, or one the agent cannot read, is
    # named as such instead of a media-user repair (3.1.0).
    "exceptions/foreign_active_route/message",
    "exceptions/unsupported_active_route/message",
    "issues/device_user_required/fix_flow/error/foreign_active_route",
    "issues/device_user_required/fix_flow/error/unsupported_active_route",
    "issues/foreign_active_route/description",
    "issues/foreign_active_route/title",
    "issues/media_setup_repair_required/fix_flow/error/foreign_active_route",
    "issues/media_setup_repair_required/fix_flow/error/unsupported_active_route",
    "issues/unsupported_active_route/description",
    "issues/unsupported_active_route/title",
    # A rule of the station's own firewall boot script before the managed block
    # closes the media ports; the Firewall repair cannot open them (3.1.0).
    "issues/firewall_blocked_before_block/description",
    "issues/firewall_blocked_before_block/title",
    # The station as an Assist satellite (3.1.0).
    "entity/button/assist_listen/name",
    "entity/switch/assist_listening_tone/name",
    "entity/select/pipeline/name",
    "entity/select/pipeline/state/preferred",
    "entity/select/vad_sensitivity/name",
    "entity/select/vad_sensitivity/state/default",
    "entity/select/vad_sensitivity/state/aggressive",
    "entity/select/vad_sensitivity/state/relaxed",
    "entity/assist_satellite/assist/name",
    "entity/assist_satellite/assist/state_attributes/last_result/name",
    "entity/assist_satellite/assist/state_attributes/last_result/state/completed",
    "entity/assist_satellite/assist/state_attributes/last_result/state/closed",
    "entity/assist_satellite/assist/state_attributes/last_result/state/stopped",
    "entity/assist_satellite/assist/state_attributes/last_result/state/yielded",
    "entity/assist_satellite/assist/state_attributes/last_result/state/device_busy",
    "entity/assist_satellite/assist/state_attributes/last_result/state/sound_path_failed",
    "entity/assist_satellite/assist/state_attributes/last_result/state/capture_failed",
    "entity/assist_satellite/assist/state_attributes/last_result/state/timeout",
    "entity/assist_satellite/assist/state_attributes/last_result/state/failed",
    "entity/assist_satellite/assist/state_attributes/last_result/state/unknown",
    "exceptions/assist_busy/message",
    "exceptions/assist_mic_busy/message",
    "exceptions/assist_mic_failed/message",
    "exceptions/assist_satellite_not_loaded/message",
    "exceptions/assist_wake_words_unsupported/message",
    "exceptions/assist_mic_announcement_busy/message",
    "exceptions/assist_mic_ring_busy/message",
    "exceptions/assist_mic_media_busy/message",
    "exceptions/assist_mic_device_busy/message",
    "exceptions/assist_mic_yielded/message",
    "exceptions/assist_mic_unsupported/message",
    # 3.2.0: the action texts moved here from services.yaml.
    "services/activate_doorbell_video/description",
    "services/activate_doorbell_video/fields/audio/description",
    "services/activate_doorbell_video/fields/audio/name",
    "services/activate_doorbell_video/name",
    "services/alarm_command/description",
    "services/alarm_command/fields/code/description",
    "services/alarm_command/fields/code/name",
    "services/alarm_command/fields/command/description",
    "services/alarm_command/fields/command/name",
    "services/alarm_command/fields/force/description",
    "services/alarm_command/fields/force/name",
    "services/alarm_command/name",
    "services/answer_call/description",
    "services/answer_call/fields/call_id/description",
    "services/answer_call/fields/call_id/name",
    "services/answer_call/name",
    "services/capture_doorbell_call/fields/announcement_path/description",
    "services/capture_doorbell_call/fields/announcement_path/name",
    "services/capture_doorbell_call/fields/call_id/description",
    "services/capture_doorbell_call/fields/call_id/name",
    "services/capture_doorbell_call/fields/duration_seconds/description",
    "services/capture_doorbell_call/fields/duration_seconds/name",
    "services/capture_doorbell_call/fields/include_audio/description",
    "services/capture_doorbell_call/fields/include_audio/name",
    "services/capture_doorbell_call/fields/output_path/description",
    "services/capture_doorbell_call/fields/output_path/name",
    "services/capture_doorbell_call/fields/press_seq/description",
    "services/capture_doorbell_call/fields/press_seq/name",
    "services/capture_doorbell_call/fields/wav_output_dir/description",
    "services/capture_doorbell_call/fields/wav_output_dir/name",
    "services/dismiss_display_notification/description",
    "services/dismiss_display_notification/fields/notification_id/name",
    "services/dismiss_display_notification/name",
    "services/evaluate_ring_analysis/description",
    "services/evaluate_ring_analysis/fields/capture_path/description",
    "services/evaluate_ring_analysis/fields/capture_path/name",
    "services/evaluate_ring_analysis/fields/decision_path/description",
    "services/evaluate_ring_analysis/fields/decision_path/name",
    "services/evaluate_ring_analysis/fields/expected_phrase/description",
    "services/evaluate_ring_analysis/fields/expected_phrase/name",
    "services/evaluate_ring_analysis/fields/result_path/description",
    "services/evaluate_ring_analysis/fields/result_path/name",
    "services/evaluate_ring_analysis/fields/unlock_on_match/description",
    "services/evaluate_ring_analysis/fields/unlock_on_match/name",
    "services/evaluate_ring_analysis/name",
    "services/hangup_call/description",
    "services/hangup_call/fields/call_id/description",
    "services/hangup_call/fields/call_id/name",
    "services/hangup_call/name",
    "services/play_latest_video_message/description",
    "services/play_latest_video_message/fields/media_player_entity_id/description",
    "services/play_latest_video_message/fields/media_player_entity_id/name",
    "services/play_latest_video_message/name",
    "services/play_latest_voice_memo/description",
    "services/play_latest_voice_memo/fields/media_player_entity_id/description",
    "services/play_latest_voice_memo/fields/media_player_entity_id/name",
    "services/play_latest_voice_memo/name",
    "services/run_action/description",
    "services/run_action/fields/action_id/description",
    "services/run_action/fields/action_id/name",
    "services/run_action/name",
    "services/run_ring_wyoming_analysis/description",
    "services/run_ring_wyoming_analysis/fields/capture_path/description",
    "services/run_ring_wyoming_analysis/fields/capture_path/name",
    "services/run_ring_wyoming_analysis/fields/expected_phrase/description",
    "services/run_ring_wyoming_analysis/fields/expected_phrase/name",
    "services/run_ring_wyoming_analysis/fields/language/description",
    "services/run_ring_wyoming_analysis/fields/language/name",
    "services/run_ring_wyoming_analysis/fields/result_path/description",
    "services/run_ring_wyoming_analysis/fields/result_path/name",
    "services/run_ring_wyoming_analysis/fields/wav_path/description",
    "services/run_ring_wyoming_analysis/fields/wav_path/name",
    "services/run_ring_wyoming_analysis/fields/wyoming_host/description",
    "services/run_ring_wyoming_analysis/fields/wyoming_host/name",
    "services/run_ring_wyoming_analysis/fields/wyoming_port/description",
    "services/run_ring_wyoming_analysis/fields/wyoming_port/name",
    "services/run_ring_wyoming_analysis/name",
    "services/show_display_notification/description",
    "services/show_display_notification/fields/actions/description",
    "services/show_display_notification/fields/actions/name",
    "services/show_display_notification/fields/expires_in/name",
    "services/show_display_notification/fields/icon/name",
    "services/show_display_notification/fields/message/name",
    "services/show_display_notification/fields/notification_id/name",
    "services/show_display_notification/fields/priority/name",
    "services/show_display_notification/fields/title/name",
    "services/show_display_notification/name",
    "services/start_home_call/description",
    "services/start_home_call/fields/duration_seconds/description",
    "services/start_home_call/fields/duration_seconds/name",
    "services/start_home_call/name",
    "services/stop_home_call/description",
    "services/stop_home_call/name",
    "services/write_text_memo/description",
    "services/write_text_memo/fields/read/description",
    "services/write_text_memo/fields/read/name",
    "services/write_text_memo/fields/text/description",
    "services/write_text_memo/fields/text/name",
    "services/write_text_memo/name",
    # The Intercom call event and the station call states calling and playback (3.3.0).
    "entity/event/intercom_call/name",
    "entity/event/intercom_call/state_attributes/answered/name",
    "entity/event/intercom_call/state_attributes/direction/name",
    "entity/event/intercom_call/state_attributes/direction/state/incoming",
    "entity/event/intercom_call/state_attributes/direction/state/outgoing",
    "entity/event/intercom_call/state_attributes/event_type/state/answered",
    "entity/event/intercom_call/state_attributes/event_type/state/ended",
    "entity/event/intercom_call/state_attributes/event_type/state/incoming",
    "entity/event/intercom_call/state_attributes/event_type/state/outgoing",
    "entity/event/intercom_call/state_attributes/event_type/state/peer_identified",
    "entity/event/intercom_call/state_attributes/kind/name",
    "entity/event/intercom_call/state_attributes/kind/state/external",
    "entity/event/intercom_call/state_attributes/kind/state/general",
    "entity/event/intercom_call/state_attributes/kind/state/internal",
    "entity/event/intercom_call/state_attributes/kind/state/pager",
    # An external call the station placed as an internal one.
    "entity/event/intercom_call/state_attributes/requested_kind/name",
    "entity/event/intercom_call/state_attributes/requested_kind/state/external",
    "entity/event/intercom_call/state_attributes/peer/name",
    "entity/event/intercom_call/state_attributes/phase/name",
    "entity/event/intercom_call/state_attributes/phase/state/answered",
    "entity/event/intercom_call/state_attributes/phase/state/ended",
    "entity/event/intercom_call/state_attributes/phase/state/ringing",
    "entity/event/intercom_call/state_attributes/reason/name",
    "entity/event/intercom_call/state_attributes/reason/state/end_frame",
    "entity/event/intercom_call/state_attributes/reason/state/station_idle",
    "entity/event/intercom_call/state_attributes/reason/state/timeout",
    "entity/sensor/station_call_state/state/calling",
    "entity/sensor/station_call_state/state/playback",
    # The Call button of an internal or external intercom unit, the station's
    # Hang up button and their refusals (3.3.0).
    "entity/button/intercom_call/name",
    "entity/button/intercom_hangup/name",
    # The station's General call and Pager buttons and their refusals (3.3.0).
    "entity/button/intercom_general_call/name",
    "entity/button/intercom_pager_call/name",
    "exceptions/intercom_general_not_configured/message",
    "exceptions/intercom_pager_not_configured/message",
    "exceptions/intercom_every_unit_failed/message",
    "exceptions/intercom_call_ambiguous_peer/message",
    "exceptions/intercom_call_busy/message",
    "exceptions/intercom_call_failed/message",
    "exceptions/intercom_call_own_address_unknown/message",
    "exceptions/intercom_call_state_unknown/message",
    "exceptions/intercom_call_unknown_peer/message",
    "exceptions/intercom_hangup_busy/message",
    "exceptions/intercom_hangup_failed/message",
    "exceptions/intercom_hangup_no_call/message",
})
# Texts of 2.10.0 that read differently now: the SSH package message names the
# package and the way out, the service name lost the model (neutral names), the
# SSH forms name the optional private key, the unfinished display write
# points to the documentation section where the step now is, the callback
# URL error reads as in English in every language (no model), and the
# services ask for a target instead of an entry id (3.1.0).
CHANGED_SINCE_2_10_0 = frozenset({
    # The page list names Page 0, the HA dashboard page, which hides the other pages (3.3.0).
    "options/step/dashboard_page_list/description",
    # The tiles step of the options explains the live stream address (3.2.0).
    "options/step/dashboard_entity_display/description",
    # A still from the video is fitted into the size, one of the display resized to it (3.1.0).
    *(f"{step}/data_description/snapshot_{side}"
      for step in ("config/step/user_visitor_snapshot", "config/step/reconfigure_visitor_snapshot",
                   "options/step/visitor_snapshot")
      for side in ("width", "height")),
    "issues/device_user_required/fix_flow/error/device_not_registered",
    "options/error/camera_quality_restart_pending",
    # German names the station "der {model}" in the save error too (3.1.0).
    "options/error/camera_quality_failed",
    # German: "Dieser {model}", as everywhere else (3.1.0).
    "options/error/camera_quality_unsupported",
    "options/step/camera_quality/description",
    "selector/device_activation_flow_action/options/add",
    "selector/device_activation_flow_action/options/edit",
    "selector/device_activation_flow_action/options/remove",
    # Devices and functions: the inventory, manual editor and stair light have separate steps.
    "config/step/reconfigure_device_activations/title",
    "config/step/user_device_activations/title",
    "selector/device_activation_flow_action/options/done",
    "selector/device_activation_mode/options/manual",
    "options/step/init/description",
    "issues/frontend_card_setup_hint/fix_flow/step/init/description",
    "issues/frontend_card_setup_hint/fix_flow/step/confirm/description",
    # The integration is called BTicino C300X/C100X since 3.0.0.
    "config/abort/already_configured",
    "config/step/user/title",
    "exceptions/entry_id_required/message",
    "exceptions/entry_not_loaded/message",
    "exceptions/unknown_entry/message",
    "issues/device_agent_update_required/fix_flow/abort/entry_not_loaded",
    "issues/device_core_qml_hook_required/fix_flow/abort/entry_not_loaded",
    "issues/device_display_followup_pending/fix_flow/abort/entry_not_loaded",
    "issues/device_user_required/fix_flow/abort/entry_not_loaded",
    "issues/frontend_card_setup_hint/fix_flow/abort/entry_not_loaded",
    "issues/media_setup_repair_required/fix_flow/abort/entry_not_loaded",
    "issues/unsupported_callback_url/fix_flow/abort/entry_not_loaded",
    "config/error/installer_dependency_missing",
    "config/error/invalid_callback_base_url",
    "config/step/bootstrap_install/description",
    "issues/device_agent_update_required/fix_flow/step/ssh_install/description",
    "issues/device_qml_transaction_stuck/description",
    "issues/unsupported_callback_url/fix_flow/error/invalid_callback_base_url",
    "options/error/invalid_callback_base_url",
    "services/capture_doorbell_call/name",
    # The activation type "light" is now "actuator" (3.1.0).
    "config/step/reconfigure_device_activations/description",
    "config/step/user_device_activations/description",
    "options/step/device_activations/description",
    "options/step/device_activations/title",
    "options/step/init/menu_option_descriptions/device_activations",
    "options/step/init/menu_options/device_activations",
    # The stair light is at the station's own address unless the user sets one (3.1.0).
    # French names the outdoor unit "poste extérieur" and the station "station" (3.1.0).
    "services/camera_picture/description",
    # French calls the stair light "lumière d'escalier" everywhere, as its button (3.1.0).
    "config/error/invalid_device_activations",
    "config/step/reconfigure_dashboard_alarm/data_description/alarm_page_entity_id",
    "config/step/user_dashboard_alarm/data_description/alarm_page_entity_id",
    "options/error/invalid_device_activations",
    "options/step/dashboard_alarm/data_description/alarm_page_entity_id",
    "selector/device_activation_item_type/options/stair_light",
    # An empty callback address uses HA's internal URL, and https automatically.
    "config/step/user/data_description/callback_base_url",
    "config/step/reconfigure/data_description/callback_base_url",
    "options/step/connection/data_description/callback_base_url",
    "issues/unsupported_callback_url/fix_flow/step/configure/description",
    # The display follow-up Repair also serves the agent install for a
    # reflashed station, where nothing failed: it says what is still to do (3.1.0).
    "issues/device_display_followup_pending/fix_flow/step/confirm/description",
    "issues/device_display_followup_pending/title",
    # Repair titles start with the entry they belong to instead of the model (3.3.0).
    *(f"issues/{key}/title" for key in (
        "agent_capability_mismatch", "device_agent_update_required", "device_agent_startup_disabled",
        "device_agent_self_test_failed", "device_agent_ui_event_watchdog", "device_display_unsupported",
        "device_core_qml_hook_required", "device_qml_transaction_stuck", "device_user_required",
        "media_setup_repair_required", "invalid_action_map", "missing_alarm_entity", "media_watchdog_timeout",
        "frontend_card_setup_hint", "unsupported_callback_url",
    )),
    *(f"issues/{step}/title" for step in (
        "device_agent_update_required/fix_flow/step/confirm", "device_agent_update_required/fix_flow/step/ssh_install",
        "device_core_qml_hook_required/fix_flow/step/confirm", "device_display_followup_pending/fix_flow/step/confirm",
        "device_user_required/fix_flow/step/confirm", "media_setup_repair_required/fix_flow/step/confirm",
        "frontend_card_setup_hint/fix_flow/step/init", "frontend_card_setup_hint/fix_flow/step/confirm",
        "unsupported_callback_url/fix_flow/step/configure",
    )),
})
# Texts of 2.10.0 that are gone: 3.1.0 removed the agent event entity, the
# doorbell state sensor, the station's door button (each unit has its own) and
# the entry id of the services, which take a target now
# (docs/dev/multi-outdoor-units.md); the two audio gains became the door level
# and the fine adjustment.
REMOVED_SINCE_2_10_0 = frozenset({
    "options/step/init/menu_option_descriptions/camera_quality",
    "options/step/init/menu_option_descriptions/features",
    "options/step/init/menu_option_descriptions/visitor_snapshot",
    "options/step/init/menu_options/camera_quality",
    "options/step/init/menu_options/features",
    "options/step/init/menu_options/visitor_snapshot",
    # Devices and functions: the inventory, manual editor and stair light have separate steps.
    "config/step/reconfigure_device_activation_item/data/device_activation_item_address",
    "config/step/reconfigure_device_activation_item/data/device_activation_item_id",
    "config/step/reconfigure_device_activation_item/data/device_activation_item_name",
    "config/step/reconfigure_device_activation_item/data/device_activation_item_type",
    "config/step/reconfigure_device_activation_item/data_description/device_activation_item_address",
    "config/step/reconfigure_device_activation_item/data_description/device_activation_item_id",
    "config/step/reconfigure_device_activation_item/data_description/device_activation_item_name",
    "config/step/reconfigure_device_activation_item/data_description/device_activation_item_type",
    "config/step/reconfigure_device_activation_item/description",
    "config/step/reconfigure_device_activation_item/title",
    "config/step/reconfigure_device_activations/data/device_activation_flow_action",
    "config/step/reconfigure_device_activations/data/device_activation_flow_target",
    "config/step/reconfigure_device_activations/data/device_activation_mode",
    "config/step/reconfigure_device_activations/data/device_activation_stair_light_n",
    "config/step/reconfigure_device_activations/data/device_activation_stair_light_p",
    "config/step/reconfigure_device_activations/data_description/device_activation_flow_action",
    "config/step/reconfigure_device_activations/data_description/device_activation_flow_target",
    "config/step/reconfigure_device_activations/data_description/device_activation_mode",
    "config/step/reconfigure_device_activations/data_description/device_activation_stair_light_n",
    "config/step/reconfigure_device_activations/data_description/device_activation_stair_light_p",
    "config/step/user_device_activation_item/data/device_activation_item_address",
    "config/step/user_device_activation_item/data/device_activation_item_id",
    "config/step/user_device_activation_item/data/device_activation_item_name",
    "config/step/user_device_activation_item/data/device_activation_item_type",
    "config/step/user_device_activation_item/data_description/device_activation_item_address",
    "config/step/user_device_activation_item/data_description/device_activation_item_id",
    "config/step/user_device_activation_item/data_description/device_activation_item_name",
    "config/step/user_device_activation_item/data_description/device_activation_item_type",
    "config/step/user_device_activation_item/description",
    "config/step/user_device_activation_item/title",
    "config/step/user_device_activations/data/device_activation_flow_action",
    "config/step/user_device_activations/data/device_activation_flow_target",
    "config/step/user_device_activations/data/device_activation_mode",
    "config/step/user_device_activations/data/device_activation_stair_light_n",
    "config/step/user_device_activations/data/device_activation_stair_light_p",
    "config/step/user_device_activations/data_description/device_activation_flow_action",
    "config/step/user_device_activations/data_description/device_activation_flow_target",
    "config/step/user_device_activations/data_description/device_activation_mode",
    "config/step/user_device_activations/data_description/device_activation_stair_light_n",
    "config/step/user_device_activations/data_description/device_activation_stair_light_p",
    "options/step/device_activation_item/data/device_activation_item_address",
    "options/step/device_activation_item/data/device_activation_item_id",
    "options/step/device_activation_item/data/device_activation_item_name",
    "options/step/device_activation_item/data/device_activation_item_type",
    "options/step/device_activation_item/data_description/device_activation_item_address",
    "options/step/device_activation_item/data_description/device_activation_item_id",
    "options/step/device_activation_item/data_description/device_activation_item_name",
    "options/step/device_activation_item/data_description/device_activation_item_type",
    "options/step/device_activation_item/description",
    "options/step/device_activation_item/title",
    "options/step/device_activations/data/device_activation_flow_action",
    "options/step/device_activations/data/device_activation_flow_target",
    "options/step/device_activations/data/device_activation_mode",
    "options/step/device_activations/data/device_activation_stair_light_n",
    "options/step/device_activations/data/device_activation_stair_light_p",
    "options/step/device_activations/data_description/device_activation_flow_action",
    "options/step/device_activations/data_description/device_activation_flow_target",
    "options/step/device_activations/data_description/device_activation_mode",
    "options/step/device_activations/data_description/device_activation_stair_light_n",
    "options/step/device_activations/data_description/device_activation_stair_light_p",
    "config/error/invalid_audio_gain",
    "config/step/reconfigure_features/data/doorstation_audio_gain_db",
    "config/step/reconfigure_features/data/ring_capture_audio_gain_db",
    "config/step/reconfigure_features/data_description/doorstation_audio_gain_db",
    "config/step/reconfigure_features/data_description/ring_capture_audio_gain_db",
    "config/step/user_features/data/doorstation_audio_gain_db",
    "config/step/user_features/data/ring_capture_audio_gain_db",
    "config/step/user_features/data_description/doorstation_audio_gain_db",
    "config/step/user_features/data_description/ring_capture_audio_gain_db",
    "entity/button/door_unlock/name",
    "entity/event/agent_event/name",
    "entity/event/agent_event/state_attributes/event_type/state/activation_executed",
    "entity/event/agent_event/state_attributes/event_type/state/agent_diagnostics_changed",
    "entity/event/agent_event/state_attributes/event_type/state/agent_restarted",
    "entity/event/agent_event/state_attributes/event_type/state/answering_machine_messages_changed",
    "entity/event/agent_event/state_attributes/event_type/state/call_ended",
    "entity/event/agent_event/state_attributes/event_type/state/call_started",
    "entity/event/agent_event/state_attributes/event_type/state/display_touch_tone_changed",
    "entity/event/agent_event/state_attributes/event_type/state/door_unlock_ended",
    "entity/event/agent_event/state_attributes/event_type/state/door_unlock_started",
    "entity/event/agent_event/state_attributes/event_type/state/doorbell_media_closed",
    "entity/event/agent_event/state_attributes/event_type/state/doorbell_pressed",
    "entity/event/agent_event/state_attributes/event_type/state/doorbell_view_requested",
    "entity/event/agent_event/state_attributes/event_type/state/home_call_answered",
    "entity/event/agent_event/state_attributes/event_type/state/home_call_ended",
    "entity/event/agent_event/state_attributes/event_type/state/home_call_started",
    "entity/event/agent_event/state_attributes/event_type/state/memos_changed",
    "entity/event/agent_event/state_attributes/event_type/state/ringer_muted",
    "entity/event/agent_event/state_attributes/event_type/state/ringer_unmuted",
    "entity/event/agent_event/state_attributes/event_type/state/ringer_volume_changed",
    "entity/event/agent_event/state_attributes/event_type/state/smartphone_forwarding_changed",
    "entity/event/agent_event/state_attributes/event_type/state/stair_light_activated",
    "entity/event/agent_event/state_attributes/event_type/state/stair_light_released",
    "entity/event/agent_event/state_attributes/event_type/state/system_metrics_changed",
    "entity/sensor/doorbell_state/name",
    "entity/sensor/doorbell_state/state/idle",
    "entity/sensor/doorbell_state/state/ringing",
    "entity/sensor/doorbell_state/state/view_requested",
    "options/error/invalid_audio_gain",
    "options/step/features/data/doorstation_audio_gain_db",
    "options/step/features/data/ring_capture_audio_gain_db",
    "options/step/features/data_description/doorstation_audio_gain_db",
    "options/step/features/data_description/ring_capture_audio_gain_db",
    "services/camera_picture/fields/entry_id/name",
    # The activation type "light" is now "actuator" (3.1.0).
    "selector/device_activation_item_type/options/light",
    # The audio codec select became a setting under Video and audio (3.1.0).
    "entity/select/audio_codec/name",
    "entity/select/audio_codec/state/pcmu",
    "entity/select/audio_codec/state/speex",
    # The camera resolution select became the Video resolution setting (3.1.0).
    "entity/select/camera_resolution/name",
    "entity/select/camera_resolution/state/high",
    "entity/select/camera_resolution/state/low",
    # 3.2.0: no code raised it any more.
    "exceptions/maintenance_action_not_supported/message",
})
# sha256 over every text of 2.10.0 (f4f75ea3) but the changed and the removed
# ones, per file:
#   json.dumps({"a/b/c": text}, sort_keys=True, ensure_ascii=False)
DIGESTS_2_10_0 = {
    "base": "c7c36d428d27e2cbd33bee0ae844915f41d0e6bf349901d3192eb9b319dfecb5",
    "en": "c7c36d428d27e2cbd33bee0ae844915f41d0e6bf349901d3192eb9b319dfecb5",
    "de": "a10d9da84e4b431edaa25888389c64f2607d6350bf91b46bee612b298c0373b3",
    "it": "0ac228383f9fa6110afc978c57d48eebc878665204b85961effe8205ae97e0f9",
    "fr": "ab42d9ae9caab8479da13d0348ee20bf04700e0340ce9761de35c0bc6bbd0ecb",
}


def c300x_digest(lang: str) -> str:
    """Every text a C300X reads that 2.10.0 had, as he reads it now."""

    texts = {
        "/".join(path): value.replace("{model}", "C300X")
        for path, value in _leaves(_load(lang)).items()
        if not any(key.endswith("_c100x") for key in path)
        and "/".join(path) not in ADDED_SINCE_2_10_0 | CHANGED_SINCE_2_10_0
    }
    return hashlib.sha256(json.dumps(texts, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def assert_c300x_unchanged(area: str = "") -> None:
    for lang in LANGUAGES:
        assert c300x_digest(lang) == DIGESTS_2_10_0[lang], (area, lang)


def test_a_c300x_reads_the_texts_of_2_10_0():
    assert_c300x_unchanged()
    for lang in LANGUAGES:
        paths = {"/".join(path) for path in _leaves(_load(lang))}
        # The declared additions and changes exist; nothing is listed for nothing.
        assert paths >= ADDED_SINCE_2_10_0 | CHANGED_SINCE_2_10_0, lang
        assert not paths & REMOVED_SINCE_2_10_0, lang


# Texts that name the other model on purpose. A C300X never sees the C100X
# issue, and the SSH key fields list the firmware each key type works on.
C300X_MAY_NAME_C100X = frozenset({
    "config/step/bootstrap_install/data_description/bootstrap_ssh_key",
    "config/step/reauth_reinstall/data_description/bootstrap_ssh_key",
    "issues/c100x_display_rolled_back/description",
})
# A C100X does not reach Page 0 or the C300X core display hook; "C300X" is
# the status page's internal name on both; the callback texts cite where a
# behaviour was proven.
C100X_MAY_NAME_C300X = frozenset({
    "config/error/dashboard_page_name_reserved",
    "options/error/dashboard_page_name_reserved",
    "options/step/dashboard_page_list/menu_option_descriptions/ha_dashboard_page",
    "options/step/ha_dashboard_page/description",
    "issues/device_display_followup_pending/fix_flow/abort/core_patch_unsupported",
    "issues/callback_address_unavailable/description",
    "issues/callback_https_unreachable/description",
})


def _twinned(path: tuple[str, ...], paths: set[tuple[str, ...]]) -> bool:
    """A C100X reads the ``_c100x`` twin of a step or key instead of this one."""

    return any(
        any(other[:i] == path[:i] and other[i] == f"{path[i]}_c100x" for other in paths)
        for i in range(len(path))
    )


def test_each_model_reads_only_its_own_name():
    for lang in ALL_LANGUAGES:
        texts = _leaves(_load(lang))
        paths = set(texts)
        for path, value in texts.items():
            key = "/".join(path)
            if any(part.endswith("_c100x") for part in path):
                c100x = value
                c300x = None
            else:
                c300x = value
                c100x = None if _twinned(path, paths) else value
            if c300x is not None and key not in C300X_MAY_NAME_C100X:
                assert "C100X" not in c300x.replace("C300X/C100X", ""), (lang, key)
            if c100x is not None and key not in C100X_MAY_NAME_C300X:
                assert "C300X" not in c100x.replace("C300X/C100X", ""), (lang, key)
    for exempt in C300X_MAY_NAME_C100X | C100X_MAY_NAME_C300X:
        assert tuple(exempt.split("/")) in _leaves(_load("base")), exempt


def _setup_flow(monkeypatch, info=None, hint=""):
    monkeypatch.setattr(config_entries.ConfigFlow, "async_show_form", lambda self, **values: values)
    monkeypatch.setattr(config_entries.ConfigFlow, "async_abort", lambda self, **values: values)
    flow = BticinoC300XConfigFlow()
    flow._setup_connection = {"agent_host": "station.invalid"}
    flow._setup_agent_info = dict(info or {})
    flow._model_hint = hint
    flow._async_current_entries = lambda: []
    return flow


def test_setup_texts_name_the_model_the_device_reported(monkeypatch):
    assert_c300x_unchanged("setup")
    for info, hint, model in (
        ({"model": "C300X"}, "", "C300X"),
        ({"model": "C100X"}, "", "C100X"),
        ({"display_kind": "qt5_ondisk"}, "", "C100X"),
        ({}, "C100X", "C100X"),
        ({}, "", EITHER),
    ):
        flow = _setup_flow(monkeypatch, info, hint)
        form = flow.async_show_form(step_id="user_features", errors={"base": "cannot_connect"})
        assert form["description_placeholders"] == {"model": model}, (info, hint)
        assert flow.async_abort(reason="cannot_connect")["description_placeholders"] == {"model": model}
    # A placeholder of the step itself stays.
    form = _setup_flow(monkeypatch).async_show_form(step_id="user", description_placeholders={"x": "1"})
    assert form["description_placeholders"] == {"model": EITHER, "x": "1"}

    assert text("en", "config", "step", "user_features", "title", model="C100X") == "BTicino C100X features"
    assert text("de", "config", "step", "user_features", "title", model="C100X") == "BTicino C100X Funktionen"
    assert text("en", "config", "step", "bootstrap_install", "data", "bootstrap_ssh_username", model="C100X") == (
        "C100X SSH user"
    )
    assert text("de", "config", "error", "invalid_auth", model="C100X") == (
        "Der C100X hat den Zugriffsschlüssel abgelehnt. Gib den aktuellen Schlüssel ein."
    )
    assert text("en", "config", "step", "user", "data", "agent_host", model=EITHER) == "Address of the C300X/C100X"


def test_a_new_c100x_entry_is_titled_after_its_model(monkeypatch):
    created = []
    monkeypatch.setattr(config_entries.ConfigFlow, "async_create_entry", lambda self, **values: created.append(values))
    for info, title, expected in (
        ({"model": "C100X"}, "BTicino C300X", "BTicino C100X"),
        ({"model": "C300X"}, "BTicino C300X", "BTicino C300X"),
        ({"model": "C100X"}, "Front door", "Front door"),
    ):
        _setup_flow(monkeypatch, info).async_create_entry(title=title, data={})
        assert created.pop()["title"] == expected


def test_reauth_and_reconfigure_name_the_model_of_their_entry(monkeypatch):
    c100x = SimpleNamespace(runtime_data=SimpleNamespace(agent_info={"model": "C100X"}))
    for source in ("reauth", "reconfigure"):
        flow = _setup_flow(monkeypatch)
        flow.context = {"source": source}
        monkeypatch.setattr(flow, "_get_reauth_entry", lambda: c100x, raising=False)
        monkeypatch.setattr(flow, "_get_reconfigure_entry", lambda: c100x, raising=False)
        assert flow.async_show_form(step_id="x")["description_placeholders"] == {"model": "C100X"}
        # An entry that is not loaded keeps the C300X text.
        monkeypatch.setattr(flow, "_get_reconfigure_entry", lambda: SimpleNamespace(), raising=False)
        monkeypatch.setattr(flow, "_get_reauth_entry", lambda: SimpleNamespace(), raising=False)
        assert flow.async_show_form(step_id="x")["description_placeholders"] == {"model": "C300X"}


C100X_ENTRY = SimpleNamespace(runtime_data=SimpleNamespace(agent_info={"model": "C100X"}), data={}, options={})
C300X_ENTRY = SimpleNamespace(runtime_data=SimpleNamespace(agent_info={"model": "C300X"}), data={}, options={})


def test_options_and_reconfigure_texts_name_the_model_of_the_entry(monkeypatch):
    assert_c300x_unchanged("reconfigure")
    for method in ("async_show_form", "async_show_menu", "async_abort"):
        monkeypatch.setattr(config_entries.OptionsFlow, method, lambda self, **values: values)
    for entry, model in ((C100X_ENTRY, "C100X"), (C300X_ENTRY, "C300X"), (SimpleNamespace(), "C300X")):
        flow = BticinoC300XOptionsFlow(entry)
        assert flow.async_show_form(step_id="connection")["description_placeholders"] == {"model": model}
        assert flow.async_show_menu(step_id="x", menu_options=[])["description_placeholders"] == {"model": model}
        assert flow.async_abort(reason="unsupported_display")["description_placeholders"] == {"model": model}

    assert text("en", "options", "step", "connection", "title", model="C100X") == "Connection to the C100X"
    assert text("de", "options", "step", "connection", "title", model="C100X") == "Verbindung zum C100X"
    assert text("en", "options", "error", "camera_quality_unsupported", model="C100X") == (
        "This C100X does not offer the camera quality setting."
    )
    assert text("en", "config", "step", "reconfigure", "title", model="C100X") == "Reconfigure BTicino C100X"
    assert text("de", "config", "step", "reconfigure_features", "data", "create_homeassistant_user", model="C100X") == (
        "Zugang für Video und Ton auf dem C100X einrichten"
    )


def test_repairs_name_the_model_of_their_entry(monkeypatch):
    from custom_components.bticino_c300x import repair_issues

    assert_c300x_unchanged("repairs")
    created = []
    monkeypatch.setattr(repair_issues.ir, "async_create_issue", lambda **values: created.append(values))
    for entry, model in ((C100X_ENTRY, "C100X"), (C300X_ENTRY, "C300X")):
        entry = SimpleNamespace(**vars(entry), entry_id="e1", title="Front door")
        repair_issues._create_issue(
            None, entry, "device_user_required", severity=repair_issues.ir.IssueSeverity.WARNING,
        )
        assert created.pop()["translation_placeholders"] == {"entry_title": "Front door", "model": model}

    # The title names the entry; the description names the model.
    assert text("en", "issues", "device_user_required", "title", model="C100X") == (
        "{entry_title}: Media user setup required"
    )
    assert text("de", "issues", "device_user_required", "title", model="C100X") == (
        "{entry_title}: Media-User-Setup erforderlich"
    )
    assert "C100X" in text("en", "issues", "device_user_required", "fix_flow", "step", "confirm", "description",
                           model="C100X")
    assert text(
        "en", "issues", "device_user_required", "fix_flow", "error", "device_not_registered", model="C100X",
    ).startswith("The C100X has not been added in the manufacturer's app yet.")


def test_exceptions_name_the_model_of_their_entry():
    from custom_components.bticino_c300x.exceptions import (
        home_assistant_error,
        service_validation_error,
    )
    from custom_components.bticino_c300x.use_cases.common import (
        ensure_text_memo_write_supported,
    )

    assert_c300x_unchanged("exceptions")
    for entry, model in ((C100X_ENTRY, "C100X"), (C300X_ENTRY, "C300X"), (None, "C300X")):
        err = service_validation_error("ring_capture_busy", entry=entry)
        assert err.translation_placeholders == {"model": model}
        err = home_assistant_error("agent_command_failed", {"x": "1"}, entry=entry)
        assert err.translation_placeholders == {"model": model, "x": "1"}
    entry = SimpleNamespace(**vars(C100X_ENTRY))
    entry.runtime_data = SimpleNamespace(agent_info={"model": "C100X"}, capabilities={})
    with pytest.raises(ServiceValidationError) as raised:
        ensure_text_memo_write_supported(entry)
    assert raised.value.translation_placeholders == {"model": "C100X"}
    # A C100X is refused in its own words, whatever its agent reports.
    assert raised.value.translation_key == "text_memo_write_not_supported_c100x"
    entry.runtime_data.capabilities = {"memos": {"supported": True, "write_text": True}}
    with pytest.raises(ServiceValidationError) as raised:
        ensure_text_memo_write_supported(entry)
    assert raised.value.translation_key == "text_memo_write_not_supported_c100x"
    c300x = SimpleNamespace(**vars(C300X_ENTRY))
    c300x.runtime_data = SimpleNamespace(agent_info={"model": "C300X"}, capabilities=entry.runtime_data.capabilities)
    ensure_text_memo_write_supported(c300x)
    for lang, word in (("en", "text memos"), ("de", "Text-Memos"), ("it", "memo testuali"), ("fr", "mémos texte")):
        message = text(lang, "exceptions", "text_memo_write_not_supported_c100x", "message", model="C100X")
        assert word in message and "C100X" in message and "agent" not in message.lower()
    assert _load("en")["exceptions"]["text_memo_write_not_supported_c100x"] == json.loads(
        LANGUAGES["base"].read_text())["exceptions"]["text_memo_write_not_supported_c100x"]


def test_a_c100x_has_no_memo_capability_left():
    from c100x_answering_capabilities import C100X, C300X

    from custom_components.bticino_c300x.capabilities import (
        events_for_capabilities,
        gate_capabilities,
        memo_text_write_supported,
        memos_supported,
    )

    c100x = gate_capabilities(dict(C100X), doorbell_video_enabled=True, c100x=True)
    assert not memos_supported(c100x) and not memo_text_write_supported(c100x)
    assert "memos.changed" not in events_for_capabilities(c100x)
    assert C100X["memos"]["supported"] is True, "the gate must not edit the agent's answer"
    c300x = gate_capabilities(dict(C300X), doorbell_video_enabled=True, c100x=False)
    assert c300x["memos"] == C300X["memos"] and "memos.changed" in events_for_capabilities(c300x)

    assert text("en", "exceptions", "text_memo_write_not_supported", "message", model="C100X") == (
        "Writing a text memo is not supported by the installed C100X device agent."
    )
    assert text("de", "exceptions", "agent_command_failed", "message", model="C100X").count("C100X") == 1
    # The integration's own name stays.
    assert text("en", "exceptions", "entry_not_loaded", "message", model="C100X").startswith("The BTicino C300X/C100X entry")


def test_the_c100x_reads_its_own_display_mechanism(monkeypatch):
    """The C100X has no Display patch and no screen reload: its pages come with one reboot."""

    from custom_components.bticino_c300x.config_flow_dashboard import dashboard_schema
    from custom_components.bticino_c300x.exceptions import service_validation_error

    for method in ("async_show_form", "async_show_menu"):
        monkeypatch.setattr(config_entries.OptionsFlow, method, lambda self, **values: values)
    for step in ("dashboard", "display", "init", "connection"):
        c100x = BticinoC300XOptionsFlow(C100X_ENTRY).async_show_form(step_id=step)["step_id"]
        assert c100x == (step if step == "connection" else f"{step}_c100x")
        assert BticinoC300XOptionsFlow(C300X_ENTRY).async_show_menu(step_id=step, menu_options=[])["step_id"] == step
    for step in ("user_dashboard", "reconfigure_dashboard"):
        assert _setup_flow(monkeypatch, {"model": "C100X"}).async_show_form(step_id=step)["step_id"] == f"{step}_c100x"
        assert _setup_flow(monkeypatch, {"model": "C300X"}).async_show_form(step_id=step)["step_id"] == step
    # A submitted twin form lands in the step that showed it.
    for flow, twin, step in (
        (BticinoC300XConfigFlow(), "user_dashboard_c100x", "user_dashboard"),
        (BticinoC300XConfigFlow(), "reconfigure_dashboard_c100x", "reconfigure_dashboard"),
        (BticinoC300XOptionsFlow(C100X_ENTRY), "dashboard_c100x", "dashboard"),
    ):
        async def original(user_input, step=step):
            return (step, user_input)

        monkeypatch.setattr(flow, f"async_step_{step}", original)
        assert asyncio.run(getattr(flow, f"async_step_{twin}")({"a": 1})) == (step, {"a": 1})

    # Alarmo: the C100X opens it from an item of the station's main menu, not from a home page button.
    for step in ("dashboard_alarm",):
        assert BticinoC300XOptionsFlow(C100X_ENTRY).async_show_form(step_id=step)["step_id"] == f"{step}_c100x"
        assert BticinoC300XOptionsFlow(C300X_ENTRY).async_show_form(step_id=step)["step_id"] == step
    for step in ("user_dashboard_alarm", "reconfigure_dashboard_alarm"):
        assert _setup_flow(monkeypatch, {"model": "C100X"}).async_show_form(step_id=step)["step_id"] == f"{step}_c100x"
        assert _setup_flow(monkeypatch, {"model": "C300X"}).async_show_form(step_id=step)["step_id"] == step
    for flow, step in (
        (BticinoC300XConfigFlow(), "user_dashboard_alarm"), (BticinoC300XConfigFlow(), "reconfigure_dashboard_alarm"),
        (BticinoC300XOptionsFlow(C100X_ENTRY), "dashboard_alarm"),
    ):
        async def original_alarm(user_input, step=step):
            return (step, user_input)

        monkeypatch.setattr(flow, f"async_step_{step}", original_alarm)
        assert asyncio.run(getattr(flow, f"async_step_{step}_c100x")({"a": 1})) == (step, {"a": 1})
    menu_word = {"base": "main menu", "en": "main menu", "de": "Hauptmenü", "it": "menu principale", "fr": "menu principal"}
    old_words = ("Display patch", "Display-Patch", "patch display", "home page", "Startseite", "pagina iniziale",
                 "page d'accueil", "Alarm page", "Alarm-Seite", "pagina Allarme", "page Alarme", "Alarm button", "Button Alarm",
                 "Der Button", "pulsante Allarme", "bouton Alarme")
    for lang in LANGUAGES:
        data = _load(lang)
        for area, step in (("config", "user_dashboard_alarm"), ("config", "reconfigure_dashboard_alarm"),
                           ("options", "dashboard_alarm")):
            twin, original = data[area]["step"][f"{step}_c100x"], data[area]["step"][step]
            assert twin["title"] == "Alarmo" and twin["data"] == original["data"], (lang, step)
            assert set(twin["data_description"]) == set(original["data_description"])
            words = json.dumps(twin, ensure_ascii=False)
            assert menu_word[lang] in twin["description"] and menu_word[lang] in twin["data_description"]["alarm_entity_id"]
            assert "{model}" in twin["description"] and "C300X" not in words
            assert not [word for word in old_words if word in words], (lang, step)
        display = json.dumps(data["options"]["step"]["display_c100x"], ensure_ascii=False)
        assert data["options"]["step"]["display_c100x"]["menu_options"]["dashboard_alarm"] == "Alarmo"
        assert not [word for word in old_words[5:] if word in display], lang

    for entry, suffix in ((C100X_ENTRY, "_c100x"), (C300X_ENTRY, ""), (None, "")):
        for key in ("display_disabled", "gui_function_patch_required"):
            assert service_validation_error(key, entry=entry).translation_key == key + suffix
        assert service_validation_error("ring_capture_busy", entry=entry).translation_key == "ring_capture_busy"

    fields = {str(key) for key in dashboard_schema(home_buttons=False).schema}
    reboot = {"base": "reboot", "en": "reboot", "de": "Neustart", "it": "riavvio", "fr": "redémarrage"}
    button = {"base": "Activate display pages", "en": "Activate display pages", "de": "Displayseiten aktivieren",
              "it": "Attiva pagine del display", "fr": "Activer les pages de l'écran"}
    for lang in LANGUAGES:
        data = _load(lang)
        twins = (
            data["config"]["step"]["user_dashboard_c100x"], data["config"]["step"]["reconfigure_dashboard_c100x"],
            data["options"]["step"]["dashboard_c100x"],
        )
        for twin in twins:
            assert set(twin["data"]) == set(twin["data_description"]) == fields, lang
            for value in (twin["description"], twin["data_description"]["device_ui_enabled"]):
                assert "C100X" in value and "C300X" not in value and "60" not in value, (lang, value)
                assert reboot[lang] in value and button[lang] in value, (lang, value)
            assert "{qml_patch_status}" not in twin["description"]
        options = data["options"]["step"]
        assert "C300X" not in json.dumps(options["display_c100x"]) + json.dumps(options["init_c100x"])
        assert set(options["init_c100x"]["menu_options"]) == set(options["init"]["menu_options"])
        assert set(options["display_c100x"]["menu_options"]) == set(options["display"]["menu_options"])
        for key in ("display_disabled_c100x", "gui_function_patch_required_c100x"):
            message = data["exceptions"][key]["message"]
            assert "C100X" in message and button[lang] in message, (lang, key)
    assert _load("en")["options"]["step"]["init_c100x"]["title"] == "C100X settings"
    assert _load("de")["options"]["step"]["init_c100x"]["title"] == "C100X-Einstellungen"
    assert _load("en")["options"]["step"]["display_c100x"]["menu_option_descriptions"]["dashboard"] == (
        _load("en")["options"]["step"]["display"]["menu_option_descriptions"]["dashboard"]
    )


def test_global_texts_name_no_model():
    """Service names are the same for every station; only the integration name stays."""

    for lang in LANGUAGES:
        for service, value in _load(lang)["services"].items():
            for field in _leaves(value).values():
                assert "C300X" not in field.replace("BTicino C300X/C100X", "") and "C100X" not in field, (lang, service)
    assert _load("en")["services"]["capture_doorbell_call"]["name"] == "Capture doorbell video"
    assert _load("de")["services"]["capture_doorbell_call"]["name"] == "Türvideo aufnehmen"


def test_the_c100x_reads_how_its_pages_are_changed():
    """The C100X has no favourites bar: its pages follow one another and end in EXIT."""

    for lang in LANGUAGES:
        data = _load(lang)
        for area, step in (("config", "user_dashboard"), ("config", "reconfigure_dashboard"), ("options", "dashboard")):
            twin = data[area]["step"][f"{step}_c100x"]["data_description"]["dashboard_navigation"]
            original = data[area]["step"][step]["data_description"]["dashboard_navigation"]
            assert "EXIT" in twin and "{model}" in twin and "EXIT" not in original, (lang, step)


# German names the station "der C300X" / "der C100X" (der
# Videosprechanlage-Monitor), always one station: the rule assumes {model} in
# the singular (some forms it rejects are right for the plural). Only rules
# that are always right for the masculine singular: no feminine or neuter
# article directly before {model}; no "der" after a dative preposition ("seit"
# is also a conjunction and is left out) or after für, auf or in; no "den"
# after mit, zu, von, bei or aus; no "ein" after für; no imperative "starte
# der". A compound such as "die {model}-Adresse" or "die {model} Display-GUI"
# takes the article of its last part (a noun follows) and stays.
_MODEL = r"\s+\{model\}(?!-|\s+[A-ZÄÖÜ])"
WRONG_GERMAN_ARTICLE = re.compile(
    r"\b(?:[Dd]ie|[Dd]iese|[Ee]ine|[Ee]iner|[Dd]as|[Dd]eine|[Kk]eine|[Ii]hre|[Zz]ur)" + _MODEL
    + r"|\b(?:[Mm]it|[Zz]u|[Vv]on|[Bb]ei|[Nn]ach|[Aa]us|[Ff]ür|[Aa]uf|[Ii]n)\s+der" + _MODEL
    + r"|\b[Ff]ür\s+ein" + _MODEL
    + r"|\b(?:[Mm]it|[Zz]u|[Vv]on|[Bb]ei|[Aa]us)\s+den" + _MODEL
    + r"|\b[Ss]tarte\s+der" + _MODEL
)


@pytest.mark.parametrize(("sentence", "wrong"), [
    ("Die {model} hat keine Text-Memos.", True),
    ("Diese {model} bietet die Einstellung nicht an.", True),
    ("Eine {model} ist nicht erreichbar.", True),
    ("Die Adresse einer {model} fehlt.", True),
    ("Lade das {model} neu.", True),
    ("Deine {model} ist nicht erreichbar.", True),
    ("Keine {model} antwortet unter dieser Adresse.", True),
    ("Ihre {model} antwortet nicht.", True),
    ("Gehe zur {model}.", True),
    ("Verbinde dich mit der {model}.", True),
    ("Die Antwort von der {model} fehlt.", True),
    ("Melde dich bei den {model} an, der gerade läuft.", True),
    ("Kopiere die Datei aus den {model}, der sie gespeichert hat.", True),
    ("Der Schlüssel für der {model} fehlt.", True),
    ("Das ist ein Update für ein {model}.", True),
    ("Die Datei liegt auf der {model}.", True),
    ("Die Datei liegt in der {model}.", True),
    ("Starte der {model} neu.", True),
    ("Der {model} hat keine Text-Memos.", False),
    ("Dieser {model} bietet die Einstellung nicht an.", False),
    ("Danach startet der {model} neu.", False),
    # "seit" is also a conjunction: a nominative follows.
    ("Seit der {model} läuft, geht es.", False),
    ("So erreichen sich Home Assistant und der {model}.", False),
    ("Starte den {model} neu.", False),
    ("Verbinde dich mit dem {model}.", False),
    ("Melde dich beim {model} an.", False),
    ("Home Assistant schaltet vom {model} aus.", False),
    ("Gehe zum {model}.", False),
    ("Der Schlüssel für den {model} fehlt.", False),
    ("Das ist ein Update für einen {model}.", False),
    ("Die Datei liegt auf dem {model}.", False),
    ("Die Datei liegt im {model}.", False),
    ("Öffne die Seite auf der {model}-Oberfläche.", False),
    ("Die Adresse des {model} fehlt.", False),
    ("IP-Adresse oder Hostname deines {model}.", False),
    ("Gib die {model}-Adresse ein.", False),
    ("Lade die {model} Display-GUI neu.", False),
    ("Wählt die Funktionen für diese {model}-Installation aus.", False),
])
def test_the_german_article_rule_classifies_samples(sentence: str, wrong: bool) -> None:
    assert bool(WRONG_GERMAN_ARTICLE.search(sentence)) is wrong


def test_german_names_the_station_with_the_masculine_article():
    texts = _leaves(_load("de"))
    assert not {"/".join(path): value for path, value in texts.items() if WRONG_GERMAN_ARTICLE.search(value)}
    assert "starte den {model} neu," in texts[("issues", "device_qml_transaction_stuck", "description")]
    assert texts[("options", "error", "camera_quality_unsupported")].startswith("Dieser {model} ")
    assert texts[("exceptions", "text_memo_write_not_supported_c100x", "message")].startswith("Der {model} ")
    device_not_registered = ("issues", "device_user_required", "fix_flow", "error", "device_not_registered")
    assert texts[device_not_registered].startswith("Der {model} ")
