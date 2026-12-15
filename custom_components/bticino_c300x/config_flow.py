"""Config flow for BTicino C300X."""

from __future__ import annotations

import asyncio
import secrets
from typing import TYPE_CHECKING, Any, cast

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.data_entry_flow import AbortFlow

from . import config_flow_auth
from .agent_update import (
    UPDATE_STATE_UP_TO_DATE,
    compare_agent_bundle,
    load_packaged_bundle_metadata,
)
from .api import (
    C300XAgentApiAuthError,
    C300XAgentApiError,
)
from .config_flow_agent import (
    async_agent_ready_for_setup as _async_agent_ready_for_setup,
)
from .config_flow_agent import (
    async_agent_setup_data as _async_agent_setup_data,
)
from .config_flow_ai import AiOptionsStep
from .config_flow_alarm import alarm_step as _alarm_step
from .config_flow_alarm import alarm_values as _alarm_values
from .config_flow_audio_codec import AudioCodecOptionsStep
from .config_flow_camera_quality import CameraQualityOptionsStep
from .config_flow_dashboard import (
    DASHBOARD_DYNAMIC_HOMEPAGE_DEFAULT as _DASHBOARD_DYNAMIC_HOMEPAGE_DEFAULT,
)
from .config_flow_dashboard import (
    DASHBOARD_PREVENT_RETURN_DEFAULT as _DASHBOARD_PREVENT_RETURN_DEFAULT,
)
from .config_flow_dashboard import (
    dashboard_dynamic_homepage as _dashboard_dynamic_homepage,
)
from .config_flow_dashboard import (
    dashboard_entity_display_has_fields as _dashboard_entity_display_has_fields,
)
from .config_flow_dashboard import (
    dashboard_entity_display_input as _dashboard_entity_display_input,
)
from .config_flow_dashboard import (
    dashboard_form_input as _dashboard_form_input,
)
from .config_flow_dashboard import (
    dashboard_input_defaults as _dashboard_input_defaults,
)
from .config_flow_dashboard import (
    dashboard_schema as _dashboard_schema,
)
from .config_flow_dashboard_pages import (
    dashboard_pages_input as _dashboard_pages_input,
)
from .config_flow_dashboard_pages import (
    dashboard_pages_placeholders as _dashboard_pages_placeholders,
)
from .config_flow_dashboard_pages import (
    dashboard_pages_schema as _dashboard_pages_schema,
)
from .config_flow_display_menu import (
    DisplayMenuSteps,
    single_page_errors,
    single_page_post,
    single_page_schema,
)
from .config_flow_features import (
    RECONFIGURED_OPTION_KEYS as _RECONFIGURED_OPTION_KEYS,
)
from .config_flow_features import (
    clear_reconfigured_option_overrides as _clear_reconfigured_option_overrides,
)
from .config_flow_features import (
    current_connection_options as _current_connection_options,
)
from .config_flow_features import (
    current_feature_options as _current_feature_options,
)
from .config_flow_features import (
    feature_input_defaults as _feature_input_defaults,
)
from .config_flow_features import keep_smartphone_ring_choice, smartphone_ring_default
from .config_flow_features import (
    options_connection_schema as _options_connection_schema,
)
from .config_flow_features import (
    options_features_schema as _options_features_schema,
)
from .config_flow_features import options_menu as _options_menu
from .config_flow_features import (
    reconfigure_connection_schema_from_current as _reconfigure_connection_schema_from_current,
)
from .config_flow_features import (
    reconfigure_features_schema_from_current as _reconfigure_features_schema_from_current,
)
from .config_flow_features import (
    webrtc_ice_policy_or_default as _webrtc_ice_policy_or_default,
)
from .config_flow_forms import (
    actions_json as _actions_json,
)
from .config_flow_forms import (
    async_display_patch_status_text as _async_display_patch_status_text,
)
from .config_flow_ha_dashboard import HaDashboardPageSteps
from .config_flow_identity import (
    async_existing_manual_discovery as _async_existing_manual_discovery,
)
from .config_flow_identity import (
    entry_connection_matches_discovery as _entry_connection_matches_discovery,
)
from .config_flow_identity import manual_setup_unique_id as _manual_setup_unique_id
from .config_flow_identity import reconfigure_unique_id as _reconfigure_unique_id
from .config_flow_identity import (
    stable_unique_id_from_setup_data as _stable_unique_id_from_setup_data,
)
from .config_flow_input import (
    _actions_json_errors,
    _agent_auth_input,
    _agent_auth_schema,
    _agent_host,
    _agent_missing_schema,
    _alarm_entity_id,
    _bootstrap_install_schema,
    _connection_input,
    _feature_input,
    _initial_connection_input,
    _non_empty_string,
    _setup_connection_schema,
    _weather_entity_id,
)
from .config_flow_inventory import DevicesSteps
from .config_flow_options_menu import OptionsMenuSteps
from .config_flow_qml import (
    QML_PATCH_STATUS_UNKNOWN as _QML_PATCH_STATUS_UNKNOWN,
)
from .config_flow_qml import (
    async_qml_patch_description_placeholders as _async_qml_patch_description_placeholders,
)
from .config_flow_snapshot import SnapshotOptionsStep, SnapshotWizardSteps
from .config_flow_speech import SpeechOptionsStep
from .config_flow_tiles import TileForm as _TileForm
from .config_flow_tiles import async_tile_entity_fields as _async_tile_entity_fields
from .config_flow_tiles import async_tile_form as _async_tile_form
from .config_flow_tiles import tile_field_errors as _tile_field_errors
from .config_flow_video_resolution import VideoResolutionOptionsStep
from .config_flow_video_setup import VideoQualityWizardStep
from .config_schemas import (
    reconfigure_connection_schema as _reconfigure_connection_schema,
)
from .config_schemas import (
    reconfigure_features_schema as _reconfigure_features_schema,
)
from .config_schemas import (
    setup_features_schema as _setup_features_schema,
)
from .const import (
    CONF_ACTIONS,
    CONF_ACTIONS_JSON,
    CONF_AGENT_HOST,
    CONF_AGENT_PORT,
    CONF_AGENT_TOKEN,
    CONF_AUDIO_FINE_GAIN_DB,
    CONF_BOOTSTRAP_INSTALL_AGENT,
    CONF_CALLBACK_BASE_URL,
    CONF_CREATE_HOMEASSISTANT_USER,
    CONF_DASHBOARD_DYNAMIC_HOMEPAGE,
    CONF_DASHBOARD_ENTITIES,
    CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES,
    CONF_DASHBOARD_NAVIGATION,
    CONF_DASHBOARD_PAGES,
    CONF_DASHBOARD_PREVENT_RETURN,
    CONF_DASHBOARD_STATUS_PAGE_ENABLED,
    CONF_DEVICE_UI_ENABLED,
    CONF_DISPLAY_FOLLOWUP_PENDING,
    CONF_DISPLAY_SETTING_PENDING,
    CONF_DOOR_AUDIO_LEVEL_DB,
    CONF_ENERGY_PAGE,
    CONF_EVENT_WEBHOOK_ID,
    CONF_EVENT_WEBHOOK_TOKEN,
    CONF_MAINTENANCE_TOKEN,
    CONF_NATIVE_TWO_WAY_AUDIO,
    CONF_ROTATE_SHARED_SECRET,
    CONF_SHARED_SECRET,
    CONF_SMARTPHONE_RING_HA,
    CONF_STATION_ID,
    CONF_VIDEO_ENABLED,
    CONF_WEBHOOK_ID,
    CONF_WEBRTC_ICE_POLICY,
    DEFAULT_AGENT_PORT,
    DEFAULT_NAME,
    DOMAIN,
    ENTRY_MINOR_VERSION,
)
from .dashboard_optional_config import optional_page_values
from .device_installer import (
    C300XDeviceInstallError,
    C300XDeviceInstallRequest,
    async_ensure_installer_dependencies,
    async_install_device_agent,
)
from .device_profile import station_model_data
from .discovery import discovery_matches_entry
from .discovery_move import (
    async_follow_proven_move,
    async_identity_proven,
    async_ipv4_addresses,
)
from .display_patch_sync import async_mark_display_setting
from .display_support import (
    DISPLAY_SUPPORTED,
    device_display_support,
    entry_display_supported,
    entry_is_c100x,
    setup_display_pages_default,
    setup_is_c100x,
)
from .entry_types import BticinoC300XConfigEntry
from .factory_login import install_login, login_model
from .install_identity import CONF_STATION_WLAN_ID
from .model_names import ModelTextConfigFlow, ModelTextOptionsFlow
from .mqtt_migration import async_migrate_legacy_mqtt_for_connection
from .station_identity import names_a_station

__all__ = [
    "_agent_auth_input",
    "_agent_auth_schema",
    "_agent_host",
    "_agent_missing_schema",
    "_alarm_entity_id",
    "_bootstrap_install_schema",
    "_clear_reconfigured_option_overrides",
    "_connection_input",
    "_feature_input",
    "_initial_connection_input",
    "_non_empty_string",
    "_setup_connection_schema",
    "_weather_entity_id",
]

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigFlowResult as FlowResult
else:
    FlowResult = dict[str, Any]

_SETUP_VIDEO_ENABLED_DEFAULT = True
_CREATE_HOMEASSISTANT_USER_DEFAULT = True


class BticinoC300XConfigFlow(
    ModelTextConfigFlow, config_flow_auth.AuthFlowSteps, VideoQualityWizardStep,
    SnapshotWizardSteps, DevicesSteps, config_entries.ConfigFlow, domain=DOMAIN,
):
    """Handle a config flow for BTicino C300X."""

    VERSION = 2
    MINOR_VERSION = ENTRY_MINOR_VERSION

    def __init__(self) -> None:
        """Initialize transient flow state."""

        super().__init__()
        self._setup_connection: dict[str, Any] = {}
        self._setup_unique_id: str | None = None
        self._setup_station_id: str | None = None
        self._setup_agent_info: dict[str, Any] = {}
        self._setup_agent_needs_token = False
        self._setup_bootstrapped = False
        # The existing entry at this address whose station lost its agent:
        # this setup installs the agent for it (see the duplicate check).
        self._setup_install_lock = asyncio.Lock()
        self._setup_pending_features: dict[str, Any] | None = None
        self._setup_feature_data: dict[str, Any] = {}
        self._setup_dashboard_input: dict[str, Any] = {}
        self._setup_alarm: dict[str, Any] = {}
        self._tile_form: _TileForm | None = None
        self._reconfigure_connection: dict[str, Any] = {}
        self._factory_login_tried = False
        self._reconfigure_feature_data: dict[str, Any] = {}
        self._reconfigure_dashboard_input: dict[str, Any] = {}
        self._reconfigure_alarm: dict[str, Any] = {}

    async def async_step_user(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Collect the C300X device address before agent auth/features."""

        errors: dict[str, str] = {}
        if user_input is not None:
            self._setup_bootstrapped = False
            self._setup_connection, errors = _initial_connection_input(
                user_input,
                include_name=True,
            )
            if errors:
                return self.async_show_form(
                    step_id="user",
                    data_schema=_setup_connection_schema(
                        user_input.get(CONF_NAME, self._proposed_name or DEFAULT_NAME),
                        user_input.get(CONF_AGENT_HOST, ""),
                        int(user_input.get(CONF_AGENT_PORT, DEFAULT_AGENT_PORT)),
                        str(user_input.get(CONF_CALLBACK_BASE_URL, "")),
                    ),
                    errors=errors,
                )

            self._setup_expected = None
            self._setup_handoff = None
            await self._async_abort_if_manual_setup_duplicate(reinstall_if_agent_missing=True)
            if self._setup_reinstall_entry is not None:
                return await self.async_step_agent_missing()
            probe = await _async_probe_agent(self.hass, self._setup_connection)
            self._setup_agent_needs_token = probe == "auth_required"
            if probe == "missing":
                return await self.async_step_agent_missing()
            return await self.async_step_agent_auth()

        return self.async_show_form(
            step_id="user",
            data_schema=_setup_connection_schema(
                self._propose_name(DEFAULT_NAME),
                "",
                DEFAULT_AGENT_PORT,
            ),
            errors=errors,
        )

    async def async_step_agent_missing(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Offer an explicit one-shot native-agent bootstrap install."""

        if not self._setup_connection:
            return await self.async_step_user()

        # Ends the setup when the entry it installs for was removed meanwhile.
        entry = self._setup_reinstall_target()
        if user_input is not None:
            if bool(user_input.get(CONF_BOOTSTRAP_INSTALL_AGENT, True)):
                self._factory_login_tried = False
                return await self.async_step_bootstrap_install()
            if self._setup_reinstall_entry is not None:
                # The station has an entry; only the agent install was missing.
                return self.async_abort(reason="already_configured")
            self._setup_agent_needs_token = False
            return await self.async_step_agent_auth()

        if entry is not None:
            # The install is for that entry: its own text names it.
            return self.async_show_form(
                step_id="agent_missing_entry",
                data_schema=_agent_missing_schema(),
                description_placeholders={"name": str(entry.title or "")},
            )
        return self.async_show_form(
            step_id="agent_missing",
            data_schema=_agent_missing_schema(),
            errors={},
        )

    async def async_step_agent_missing_entry(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """The agent_missing choice for the entry at the setup's address."""

        return await self.async_step_agent_missing(user_input)

    async def async_step_bootstrap_install(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Install the native agent before collecting HA feature options."""

        if not self._setup_connection:
            return await self.async_step_user()

        async with self._setup_install_lock:
            done = self._setup_handoff
            if done is None or done.result is None:
                try:
                    if self._setup_install_task is not None:
                        # Rejoin a submit whose request was cancelled during SSH.
                        await self._async_wait_for_install()
                    elif user_input is not None or not self._factory_login_tried:
                        self._factory_login_tried = True
                        await self._async_ssh_setup_install(user_input)
                    else:
                        return self.async_show_form(step_id="bootstrap_install", data_schema=_bootstrap_install_schema())
                except C300XDeviceInstallError as err:
                    if not err.keys_written:
                        if self._c100x_install_refused(err):
                            return await self._async_ask_c100x_opt_in("install", user_input)
                        if refused := self._setup_reinstall_refused(err):
                            return refused
                    return self.async_show_form(
                        step_id="bootstrap_install", data_schema=_bootstrap_install_schema(), errors={"base": err.reason},
                    )
            return await self.async_step_bootstrap_verify({})

    async def _async_ssh_setup_install(self, user_input: dict[str, Any] | None) -> None:
        self._setup_reinstall_target()
        prior = self._setup_handoff
        if prior is not None:
            prior.require_current(self.hass)
        intent, owners = self._setup_owners()
        host, port = self._setup_install_endpoint()
        await self._async_abort_if_manual_setup_duplicate()
        addresses = await async_ipv4_addresses(host)
        if len(addresses) != 1:
            raise C300XDeviceInstallError("invalid_device_host")
        endpoint = (addresses[0], port)
        await async_ensure_installer_dependencies(self.hass)
        if ((host, port) != self._setup_install_endpoint() or (prior is not None and prior.endpoint != endpoint)
                or self._setup_owners()[0] != intent):
            raise AbortFlow("reinstall_entry_removed")
        for owner in owners.values():
            owner.require_current(self.hass)
        self._setup_connection[CONF_AGENT_HOST] = endpoint[0]
        request = C300XDeviceInstallRequest(
            host=endpoint[0], agent_port=port, **install_login(user_input, self._setup_login_model()),
            apply_gui_patch=False, identity=intent, c100x_confirmed=self._c100x_confirmed or self._setup_expected is not None,
        )
        keys = self._setup_install_keys()
        await self._async_wait_for_install(self._async_install_and_record(
            lambda: async_install_device_agent(request, api_token=keys[0], maintenance_token=keys[1]),
            owners, endpoint, keys,
        ))

    def _setup_install_endpoint(self) -> tuple[str, int]:
        return self._setup_connection[CONF_AGENT_HOST], int(self._setup_connection.get(CONF_AGENT_PORT, DEFAULT_AGENT_PORT))

    def _show_bootstrap_verify_error(self, reason: str) -> FlowResult:
        return self.async_show_form(step_id="bootstrap_verify", data_schema=vol.Schema({}), errors={"base": reason})

    async def async_step_bootstrap_verify(self, user_input: dict[str, Any] | None = None) -> FlowResult:
        """Retry only HTTP after SSH completed. No SSH credentials or generated replacement keys."""
        done = self._setup_handoff
        if done is None or done.result is None or done.endpoint != self._setup_install_endpoint():
            return self.async_abort(reason="reinstall_entry_removed")
        done.require_current(self.hass)
        if user_input is None:
            return self.async_show_form(step_id="bootstrap_verify", data_schema=vol.Schema({}))
        if done.binding.reuse_existing:
            return await self._async_finish_reattach(done)

        host, port = done.endpoint
        api_token, maintenance_token = done.keys
        if not await async_identity_proven(self.hass, host, port, done.binding.station_id, api_token):
            return self._show_bootstrap_verify_error("device_install_verify_failed")
        done.require_current(self.hass)
        connection = {**self._setup_connection, CONF_AGENT_HOST: host, CONF_AGENT_PORT: port,
                      CONF_AGENT_TOKEN: api_token, CONF_MAINTENANCE_TOKEN: maintenance_token}
        try:
            setup = await _async_agent_ready_for_setup(self.hass, connection, api_token=api_token)
        except C300XAgentApiError:
            return self._show_bootstrap_verify_error("device_install_verify_failed")
        done.require_current(self.hass)
        unique_id = _stable_unique_id_from_setup_data(setup)
        if not discovery_matches_entry(unique_id, done.binding.station_id):
            return self.async_abort(reason="unique_id_mismatch")
        bundle = await asyncio.to_thread(load_packaged_bundle_metadata)
        done.require_current(self.hass)
        if compare_agent_bundle(setup, bundle).state != UPDATE_STATE_UP_TO_DATE:
            return self._show_bootstrap_verify_error("device_install_verify_failed")
        if done.owner is not None:
            return await self._async_finish_written_owner(done)

        if done.binding.wlan_id is not None:
            connection[CONF_STATION_WLAN_ID] = done.binding.wlan_id
        if done.result.display_pending:
            connection[CONF_DISPLAY_FOLLOWUP_PENDING] = False
        self._setup_connection = connection
        self._setup_agent_info = setup
        self._setup_unique_id = unique_id
        self._setup_bootstrapped = True
        self._async_abort_duplicate_setup_flows(cast(str, unique_id))
        self._note_installed_station(done.result)
        try:
            if login_model(self._setup_agent_info) == "C300X":
                await async_migrate_legacy_mqtt_for_connection(
                    self.hass, connection, api_token=api_token, maintenance_token=maintenance_token,
                )
        except C300XAgentApiError:
            return self._show_bootstrap_verify_error("device_install_verify_failed")
        self._setup_agent_needs_token = False
        return await self.async_step_user_features()

    async def _async_abort_if_manual_setup_duplicate(
        self, *, reinstall_if_agent_missing: bool = False,
    ) -> None:
        """Abort duplicate manual setup before any device mutation can run.

        An entry under its station's identity at this address whose station
        answers no agent (a reflash removed it, or its firewall drops the
        port) is no duplicate when asked: the setup goes on to the agent
        install for that entry, which first proves over SSH that the station
        is the entry's. A station whose agent answers, even with an auth
        error, is already configured, and so is an entry under its address.
        """

        unique_id = _manual_setup_unique_id(self._setup_connection)
        await self.async_set_unique_id(unique_id)
        duplicate = None
        for entry in self._async_current_entries():
            if entry.unique_id == unique_id or _entry_connection_matches_discovery(
                entry, self._setup_connection,
            ):
                duplicate = entry
                break
        if duplicate is not None:
            if self._setup_reinstall_target() is duplicate:
                return
            if (
                reinstall_if_agent_missing
                # Only an entry under its station's name: the install proves
                # over SSH that it reached that station. An entry without one
                # (none, an address, the agent's fallback) has nothing to
                # prove it by.
                and names_a_station(duplicate.unique_id)
            ):
                self._setup_expect_entry(duplicate)
                if await _async_probe_agent(self.hass, self._setup_connection) == "missing":
                    self._setup_reinstall_target()
                    return
                self._setup_expected = None
        self._abort_if_unique_id_configured()
        if duplicate is not None:
            raise AbortFlow("already_configured")

    async def async_step_zeroconf(
        self, discovery_info: Any
    ) -> FlowResult:
        """Start setup from a C300X or C100X native-agent mDNS advertisement."""

        from .discovery import (
            discovery_connection_updates,
            discovery_display_name,
            discovery_model,
            discovery_model_conflicts,
            discovery_unique_id,
        )

        properties = getattr(discovery_info, "properties", {}) or {}
        host = str(getattr(discovery_info, "host", "") or "").strip()
        port = int(
            getattr(discovery_info, "port", DEFAULT_AGENT_PORT) or DEFAULT_AGENT_PORT
        )
        try:
            connection = discovery_connection_updates(host, port)
        except (TypeError, ValueError):
            return self.async_abort(reason="cannot_connect")

        discovered_unique_id = discovery_unique_id(properties)
        model = discovery_model(getattr(discovery_info, "type", ""), getattr(discovery_info, "name", ""))
        self._model_hint = model
        # A known entry of the other model is never matched, renewed or moved.
        if discovered_unique_id is not None and any(
            discovery_matches_entry(discovered_unique_id, entry.unique_id)
            and discovery_model_conflicts(entry, model)
            for entry in self._async_current_entries()
        ):
            return self.async_abort(reason="model_mismatch")
        unique_id = discovered_unique_id or DOMAIN
        await self.async_set_unique_id(unique_id)
        self._async_request_existing_entry_event_registration(
            discovered_unique_id,
            connection,
            discovery_matches_entry=discovery_matches_entry,
        )
        # mDNS is untrusted: a known station is followed to a new address only
        # after it proves the saved identity there (discovery_move).
        if await async_follow_proven_move(self, discovered_unique_id, connection, model=model):
            return self.async_abort(reason="already_configured")
        self._abort_if_unique_id_configured()
        # A later mDNS identity merges into an existing manual setup entry.
        existing_entry_abort = cast(FlowResult | None, await _async_existing_manual_discovery(
            self, discovered_unique_id, connection,
            discovery_matches_entry, _async_agent_setup_data, model=model,
        ))
        if existing_entry_abort is not None:
            return existing_entry_abort
        display_name = self._discovery_name(discovery_display_name(
            properties,
            getattr(discovery_info, "name", DEFAULT_NAME),
        ), model)
        self.context["title_placeholders"] = {
            "name": display_name,
        }
        self._setup_connection = {
            CONF_NAME: display_name,
            CONF_AGENT_HOST: connection[CONF_AGENT_HOST],
            CONF_AGENT_PORT: connection[CONF_AGENT_PORT],
        }
        probe = await _async_probe_agent(self.hass, self._setup_connection)
        self._setup_agent_needs_token = probe == "auth_required"
        if probe == "missing":
            return self.async_abort(reason="cannot_connect")
        return await self.async_step_agent_auth()

    @callback
    def _async_request_existing_entry_event_registration(
        self,
        discovered_unique_id: str | None,
        connection: dict[str, Any],
        *,
        discovery_matches_entry: Any,
    ) -> None:
        """Ask a loaded matching entry to renew its runtime agent subscription."""

        if discovered_unique_id is None:
            return
        current_entries = getattr(self, "_async_current_entries", None)
        if current_entries is None:
            return
        for entry in current_entries():
            if not discovery_matches_entry(
                discovered_unique_id,
                str(getattr(entry, "unique_id", "") or ""),
            ):
                continue
            if not _entry_connection_matches_discovery(entry, connection):
                return
            self._async_request_event_registration(entry)
            return

    @callback
    def _async_request_event_registration(
        self,
        entry: BticinoC300XConfigEntry,
    ) -> None:
        """Trigger HA-to-agent runtime subscription renewal for a loaded entry."""

        from .events import async_request_agent_event_registration

        async_request_agent_event_registration(self.hass, entry)

    async def async_step_user_features(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Collect initial C300X feature settings."""

        if not self._setup_connection:
            return await self.async_step_user()

        media = _SETUP_VIDEO_ENABLED_DEFAULT
        errors: dict[str, str] = {}
        if user_input is not None:
            feature_data, errors = _feature_input(
                user_input,
                default_video_enabled=media,
                default_create_homeassistant_user=media,
            )
            if errors:
                return self.async_show_form(
                    step_id="user_features",
                    data_schema=_setup_features_schema(
                        bool(
                            user_input.get(
                                CONF_VIDEO_ENABLED,
                                media,
                            )
                        ),
                        default_create_homeassistant_user=bool(
                            user_input.get(
                                CONF_CREATE_HOMEASSISTANT_USER,
                                media,
                            )
                        ),
                        default_native_two_way_audio=feature_data[CONF_NATIVE_TWO_WAY_AUDIO],
                        default_smartphone_ring_ha=feature_data[CONF_SMARTPHONE_RING_HA],
                    ),
                    errors=errors,
            )

            self._setup_feature_data = feature_data
            if feature_data[CONF_VIDEO_ENABLED]:
                return await self.async_step_user_video_quality()
            return await self.async_step_user_device_activations()

        return self.async_show_form(
            step_id="user_features",
            data_schema=_setup_features_schema(
                media,
                default_create_homeassistant_user=media,
            ),
            errors=errors,
        )

    async def async_step_user_device_activations(
        self, user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        if not self._setup_feature_data:
            return await self.async_step_user_features()
        form = await self._async_devices(
            "user_device_activations", self._setup_connection, self._setup_feature_data, user_input,
        )
        if form is not None:
            return form
        return await self.async_step_user_dashboard_alarm()

    async def async_step_user_dashboard_alarm(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Collect Alarmo and the quick action of the display's Alarm page."""

        if not self._setup_feature_data:
            return await self.async_step_user_features()
        saved, form = _alarm_step(self, "user_dashboard_alarm", self._setup_alarm, user_input)
        if form is not None:
            return form
        self._setup_alarm = _alarm_values(saved or {})
        return await self.async_step_user_dashboard()

    async def async_step_user_dashboard(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Collect initial C300X display dashboard settings."""

        if not self._setup_feature_data:
            return await self.async_step_user_features()
        if device_display_support(self._setup_agent_info) is False:
            self._setup_dashboard_input = {
                **_dashboard_input_defaults({CONF_DEVICE_UI_ENABLED: False}), **self._setup_alarm,
            }
            return await self._async_create_setup_entry_from_dashboard({})
        errors: dict[str, str] = {}
        if user_input is not None:
            self._setup_dashboard_input = {
                **_dashboard_input_defaults(user_input),
                **self._setup_alarm,
            }
            if self._setup_dashboard_input[CONF_DEVICE_UI_ENABLED]:
                errors = _actions_json_errors(self._setup_dashboard_input)
                if errors:
                    return await self._async_show_user_dashboard_form(user_input, errors)
                return self._async_show_user_dashboard_pages_form(None, errors)
            return await self._async_create_setup_entry_from_dashboard(errors)

        return await self._async_show_user_dashboard_form(user_input, errors)

    async def async_step_user_dashboard_pages(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Collect the pages of the initial C300X display dashboard."""

        if device_display_support(self._setup_agent_info) is False:
            return self.async_abort(reason="unsupported_display")
        if not self._setup_dashboard_input:
            return await self.async_step_user_dashboard()
        errors: dict[str, str] = {}
        if user_input is not None:
            dashboard_input, errors = _dashboard_pages_input(
                self._setup_dashboard_input, user_input
            )
            if errors:
                return self._async_show_user_dashboard_pages_form(user_input, errors)
            self._setup_dashboard_input = dashboard_input
            if _dashboard_entity_display_has_fields(self._setup_dashboard_input):
                return await self._async_show_user_dashboard_entity_display_form(None, errors)
            return await self._async_create_setup_entry_from_dashboard(errors)
        return self._async_show_user_dashboard_pages_form(None, errors)

    def _async_show_user_dashboard_pages_form(
        self,
        user_input: dict[str, Any] | None,
        errors: dict[str, str],
    ) -> FlowResult:
        """Show the pages of the initial C300X display dashboard."""

        schema = _dashboard_pages_schema(self._setup_dashboard_input, user_input)
        return self.async_show_form(
            step_id="user_dashboard_pages",
            data_schema=schema,
            errors=errors,
            description_placeholders=_dashboard_pages_placeholders(
                self._setup_dashboard_input, user_input
            ),
        )

    async def async_step_user_dashboard_entity_display(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Collect per-entity display labels for the initial C300X dashboard."""

        if device_display_support(self._setup_agent_info) is False:
            return self.async_abort(reason="unsupported_display")
        if not self._setup_dashboard_input:
            return await self.async_step_user_dashboard()
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = await _async_tile_entity_fields(
                self, self._setup_dashboard_input, user_input
            )
            self._setup_dashboard_input[CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES] = (
                _dashboard_input_defaults(
                    _dashboard_entity_display_input(
                        self._setup_dashboard_input,
                        user_input,
                    )
                )[CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES]
            )
            return await self._async_create_setup_entry_from_dashboard(errors)
        return await self._async_show_user_dashboard_entity_display_form(user_input, errors)

    async def _async_create_setup_entry_from_dashboard(
        self,
        errors: dict[str, str],
    ) -> FlowResult:
        """Create the setup entry from collected setup feature/dashboard pages."""

        feature_data, errors = _feature_input(
            {**self._setup_feature_data, **self._setup_dashboard_input},
            default_video_enabled=_SETUP_VIDEO_ENABLED_DEFAULT,
        )
        if errors:
            return await self._async_show_user_dashboard_form(
                self._setup_dashboard_input,
                errors,
            )
        return await self._async_create_setup_entry(feature_data)

    async def _async_show_user_dashboard_form(
        self,
        user_input: dict[str, Any] | None,
        errors: dict[str, str],
    ) -> FlowResult:
        """Show initial C300X display dashboard settings."""

        return self.async_show_form(
            step_id="user_dashboard",
            data_schema=_dashboard_schema(
                str((user_input or {}).get(CONF_ACTIONS_JSON, "")),
                bool(
                    (user_input or {}).get(
                        CONF_DASHBOARD_PREVENT_RETURN,
                        _DASHBOARD_PREVENT_RETURN_DEFAULT,
                    )
                ),
                default_dashboard_dynamic_homepage=_dashboard_dynamic_homepage(
                    (user_input or {}).get(
                        CONF_DASHBOARD_DYNAMIC_HOMEPAGE,
                        _DASHBOARD_DYNAMIC_HOMEPAGE_DEFAULT,
                    )
                ),
                default_device_ui_enabled=bool(
                    (user_input or {}).get(
                        CONF_DEVICE_UI_ENABLED,
                        setup_display_pages_default(self._setup_agent_info),
                    )
                ),
                default_dashboard_navigation=(user_input or {}).get(CONF_DASHBOARD_NAVIGATION),
                home_buttons=not setup_is_c100x(self._setup_agent_info),
            ),
            errors=errors,
            description_placeholders={
                "qml_patch_status": await _async_display_patch_status_text(
                    _QML_PATCH_STATUS_UNKNOWN, self.hass
                ),
            },
        )

    async def _async_show_user_dashboard_entity_display_form(
        self,
        user_input: dict[str, Any] | None,
        errors: dict[str, str],
    ) -> FlowResult:
        """Show initial per-entity C300X display dashboard settings."""

        return self.async_show_form(
            step_id="user_dashboard_entity_display",
            data_schema=(
                await _async_tile_form(
                    self,
                    self._setup_dashboard_input,
                    (user_input or self._setup_dashboard_input).get(
                        CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES,
                        {},
                    ),
                )
            ).schema,
            errors=errors,
        )

    async def _async_create_setup_entry(
        self,
        feature_data: dict[str, Any],
    ) -> FlowResult:
        """Create the initial config entry after feature collection."""

        errors = await self._async_validate_setup_identity()
        if errors:
            self._setup_pending_features = feature_data
            self._note_setup_rejection(errors, self._setup_connection)
            return self._show_agent_auth(errors)
        self._setup_pending_features = None
        display_supported = device_display_support(self._setup_agent_info)
        if display_supported is False:
            feature_data = {**feature_data, CONF_DEVICE_UI_ENABLED: False}

        if self._setup_unique_id is not None:
            self._async_abort_duplicate_setup_flows(self._setup_unique_id)
            await self.async_set_unique_id(
                self._setup_unique_id,
                raise_on_progress=False,
            )
        else:
            await self.async_set_unique_id(
                _manual_setup_unique_id(self._setup_connection)
            )
        self._abort_if_unique_id_configured()

        title = self._setup_connection.pop(CONF_NAME).strip() or DEFAULT_NAME
        return self.async_create_entry(
            title=title,
            data={
                **self._setup_connection,
                **feature_data,
                **({DISPLAY_SUPPORTED: display_supported} if display_supported is not None else {}),
                CONF_STATION_ID: self._setup_station_id,
                **station_model_data(self._setup_agent_info),
                CONF_WEBHOOK_ID: secrets.token_urlsafe(24),
                CONF_SHARED_SECRET: secrets.token_urlsafe(32),
                CONF_EVENT_WEBHOOK_ID: secrets.token_urlsafe(24),
                CONF_EVENT_WEBHOOK_TOKEN: secrets.token_urlsafe(32),
                # The first start applies the Display setting to the device.
                CONF_DISPLAY_SETTING_PENDING: True,
            },
            options={
                CONF_ACTIONS: feature_data[CONF_ACTIONS],
                CONF_DASHBOARD_PREVENT_RETURN: feature_data[
                    CONF_DASHBOARD_PREVENT_RETURN
                ],
                CONF_DASHBOARD_ENTITIES: feature_data[CONF_DASHBOARD_ENTITIES],
                CONF_DASHBOARD_PAGES: feature_data[CONF_DASHBOARD_PAGES],
                CONF_DASHBOARD_NAVIGATION: feature_data[CONF_DASHBOARD_NAVIGATION],
                CONF_ENERGY_PAGE: feature_data[CONF_ENERGY_PAGE],
                **optional_page_values(feature_data),
                CONF_DASHBOARD_STATUS_PAGE_ENABLED: feature_data[CONF_DASHBOARD_STATUS_PAGE_ENABLED],
                CONF_DASHBOARD_DYNAMIC_HOMEPAGE: feature_data[
                    CONF_DASHBOARD_DYNAMIC_HOMEPAGE
                ],
                CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES: feature_data[
                    CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES
                ],
            },
        )

    async def async_step_reconfigure(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Reconfigure agent connection and maintenance settings."""

        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}

        if user_input is not None:
            self._reconfigure_connection, errors = _connection_input(
                user_input,
                include_rotate=True,
                saved=_current_connection_options(entry),
            )
            if not errors:
                _, errors = await config_flow_auth.async_validate_entry_connection(
                    self.hass, entry, self._reconfigure_connection,
                )
            if errors:
                return self.async_show_form(
                    step_id="reconfigure",
                    data_schema=_reconfigure_connection_schema(
                        user_input.get(CONF_AGENT_HOST, ""),
                        int(user_input.get(CONF_AGENT_PORT, DEFAULT_AGENT_PORT)),
                        str(user_input.get(CONF_AGENT_TOKEN, "")),
                        str(user_input.get(CONF_MAINTENANCE_TOKEN, "")),
                        str(user_input.get(CONF_CALLBACK_BASE_URL, "")),
                    ),
                    errors=errors,
                )

            return await self.async_step_reconfigure_features()

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=_reconfigure_connection_schema_from_current(entry),
            errors=errors,
        )

    async def async_step_reconfigure_features(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Reconfigure media and display feature settings."""

        entry = self._get_reconfigure_entry()
        if not self._reconfigure_connection:
            self._reconfigure_connection = {
                **_current_connection_options(entry),
                CONF_ROTATE_SHARED_SECRET: False,
            }

        feature_defaults = _current_feature_options(entry)
        errors: dict[str, str] = {}
        if user_input is not None:
            feature_input = _feature_input_defaults(user_input, feature_defaults)
            feature_data, errors = _feature_input(
                feature_input, smartphone_ring_available=smartphone_ring_default(entry) is not None,
            )
            if errors:
                return self.async_show_form(
                    step_id="reconfigure_features",
                    data_schema=_reconfigure_features_schema(
                        bool(user_input.get(CONF_VIDEO_ENABLED, False)),
                        default_create_homeassistant_user=bool(
                            user_input.get(
                                CONF_CREATE_HOMEASSISTANT_USER,
                                feature_defaults[CONF_CREATE_HOMEASSISTANT_USER],
                            )
                        ),
                        default_door_audio_level_db=int(feature_data[CONF_DOOR_AUDIO_LEVEL_DB]),
                        default_smartphone_ring_ha=smartphone_ring_default(entry, feature_data[CONF_SMARTPHONE_RING_HA]),
                        default_audio_fine_gain_db=int(feature_data[CONF_AUDIO_FINE_GAIN_DB]),
                        default_webrtc_ice_policy=_webrtc_ice_policy_or_default(
                            user_input.get(
                                CONF_WEBRTC_ICE_POLICY,
                                feature_defaults[CONF_WEBRTC_ICE_POLICY],
                            )
                        ),
                        default_native_two_way_audio=feature_data[CONF_NATIVE_TWO_WAY_AUDIO],
                    ),
                    errors=errors,
                    description_placeholders=(
                        await _async_qml_patch_description_placeholders(entry)
                    ),
            )

            self._reconfigure_feature_data = feature_data
            if feature_data[CONF_VIDEO_ENABLED]:
                # Visitor images exist only with video; the step is skipped without it.
                return await self.async_step_reconfigure_visitor_snapshot()
            return await self.async_step_reconfigure_device_activations()

        return self.async_show_form(
            step_id="reconfigure_features",
            data_schema=_reconfigure_features_schema_from_current(entry),
            errors=errors,
            description_placeholders=await _async_qml_patch_description_placeholders(
                entry
            ),
        )

    async def async_step_reconfigure_device_activations(
        self, user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        if not self._reconfigure_feature_data:
            return await self.async_step_reconfigure_features()
        form = await self._async_devices(
            "reconfigure_device_activations", self._reconfigure_connection, self._reconfigure_feature_data, user_input,
        )
        if form is not None:
            return form
        return await self.async_step_reconfigure_dashboard_alarm()

    async def async_step_reconfigure_dashboard_alarm(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Reconfigure Alarmo and the quick action of the display's Alarm page."""

        if not self._reconfigure_feature_data:
            return await self.async_step_reconfigure_features()
        current = self._reconfigure_alarm or _alarm_values(
            _current_feature_options(self._get_reconfigure_entry())
        )
        saved, form = _alarm_step(self, "reconfigure_dashboard_alarm", current, user_input)
        if form is not None:
            return form
        self._reconfigure_alarm = _alarm_values(saved or {})
        return await self.async_step_reconfigure_dashboard()

    async def async_step_reconfigure_dashboard(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Reconfigure C300X display dashboard settings."""

        entry = self._get_reconfigure_entry()
        feature_defaults = _current_feature_options(entry)
        if not self._reconfigure_feature_data:
            return await self.async_step_reconfigure_features()
        if not entry_display_supported(entry):
            # Keep saved layouts intact; the capability gate makes them inert.
            self._reconfigure_dashboard_input = {
                **_dashboard_input_defaults({}, feature_defaults), **self._reconfigure_alarm,
            }
            return await self._async_finish_reconfigure_from_dashboard(feature_defaults, {})
        errors: dict[str, str] = {}
        if user_input is not None:
            self._reconfigure_dashboard_input = {
                **_dashboard_input_defaults(
                    _dashboard_form_input(user_input),
                    feature_defaults,
                ),
                **self._reconfigure_alarm,
            }
            if self._reconfigure_dashboard_input[CONF_DEVICE_UI_ENABLED]:
                errors = _actions_json_errors(self._reconfigure_dashboard_input)
                if errors:
                    return await self._async_show_reconfigure_dashboard_form(
                        user_input,
                        feature_defaults,
                        errors,
                    )
                return self._async_show_reconfigure_dashboard_pages_form(None, errors)
            return await self._async_finish_reconfigure_from_dashboard(
                feature_defaults,
                errors,
            )

        return await self._async_show_reconfigure_dashboard_form(
            user_input,
            feature_defaults,
            errors,
        )

    async def async_step_reconfigure_dashboard_pages(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Reconfigure the pages of the C300X display dashboard."""

        entry = self._get_reconfigure_entry()
        if not entry_display_supported(entry):
            return self.async_abort(reason="unsupported_display")
        feature_defaults = _current_feature_options(entry)
        if not self._reconfigure_dashboard_input:
            return await self.async_step_reconfigure_dashboard()
        errors: dict[str, str] = {}
        if user_input is not None:
            dashboard_input, errors = _dashboard_pages_input(
                self._reconfigure_dashboard_input, user_input
            )
            if errors:
                return self._async_show_reconfigure_dashboard_pages_form(user_input, errors)
            self._reconfigure_dashboard_input = dashboard_input
            if _dashboard_entity_display_has_fields(self._reconfigure_dashboard_input):
                return await self._async_show_reconfigure_dashboard_entity_display_form(
                    None,
                    feature_defaults,
                    errors,
                )
            return await self._async_finish_reconfigure_from_dashboard(
                feature_defaults,
                errors,
            )
        return self._async_show_reconfigure_dashboard_pages_form(None, errors)

    def _async_show_reconfigure_dashboard_pages_form(
        self,
        user_input: dict[str, Any] | None,
        errors: dict[str, str],
    ) -> FlowResult:
        """Show the pages of the C300X display dashboard for reconfigure."""

        schema = _dashboard_pages_schema(self._reconfigure_dashboard_input, user_input)
        return self.async_show_form(
            step_id="reconfigure_dashboard_pages",
            data_schema=schema,
            errors=errors,
            description_placeholders=_dashboard_pages_placeholders(
                self._reconfigure_dashboard_input, user_input
            ),
        )

    async def async_step_reconfigure_dashboard_entity_display(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Reconfigure per-entity C300X display dashboard labels."""

        entry = self._get_reconfigure_entry()
        if not entry_display_supported(entry):
            return self.async_abort(reason="unsupported_display")
        feature_defaults = _current_feature_options(entry)
        if not self._reconfigure_dashboard_input:
            return await self.async_step_reconfigure_dashboard()
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = await _async_tile_entity_fields(
                self, self._reconfigure_dashboard_input, user_input
            )
            self._reconfigure_dashboard_input[
                CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES
            ] = _dashboard_input_defaults(
                _dashboard_entity_display_input(
                    self._reconfigure_dashboard_input,
                    user_input,
                ),
                feature_defaults,
            )[CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES]
            return await self._async_finish_reconfigure_from_dashboard(
                feature_defaults,
                errors,
            )
        return await self._async_show_reconfigure_dashboard_entity_display_form(
            user_input,
            feature_defaults,
            errors,
        )

    async def _async_finish_reconfigure_from_dashboard(
        self,
        feature_defaults: dict[str, Any],
        errors: dict[str, str],
    ) -> FlowResult:
        """Finish reconfigure from collected dashboard pages."""

        feature_data, errors = _feature_input(
            {**self._reconfigure_feature_data, **self._reconfigure_dashboard_input}
        )
        if errors:
            return await self._async_show_reconfigure_dashboard_form(
                self._reconfigure_dashboard_input,
                feature_defaults,
                errors,
            )
        return await self._async_finish_reconfigure(feature_data)

    async def _async_show_reconfigure_dashboard_form(
        self,
        user_input: dict[str, Any] | None,
        feature_defaults: dict[str, Any],
        errors: dict[str, str],
    ) -> FlowResult:
        """Show reconfigure C300X display dashboard settings."""

        entry = self._get_reconfigure_entry()
        return self.async_show_form(
            step_id="reconfigure_dashboard",
            data_schema=_dashboard_schema(
                str(
                    (user_input or {}).get(
                        CONF_ACTIONS_JSON,
                        _actions_json(feature_defaults[CONF_ACTIONS]),
                    )
                ),
                bool(
                    (user_input or {}).get(
                        CONF_DASHBOARD_PREVENT_RETURN,
                        feature_defaults[CONF_DASHBOARD_PREVENT_RETURN],
                    )
                ),
                default_dashboard_dynamic_homepage=_dashboard_dynamic_homepage(
                    (user_input or {}).get(
                        CONF_DASHBOARD_DYNAMIC_HOMEPAGE,
                        feature_defaults[CONF_DASHBOARD_DYNAMIC_HOMEPAGE],
                    )
                ),
                default_device_ui_enabled=bool(
                    (user_input or {}).get(
                        CONF_DEVICE_UI_ENABLED,
                        feature_defaults[CONF_DEVICE_UI_ENABLED],
                    )
                ),
                default_dashboard_navigation=(user_input or {}).get(
                    CONF_DASHBOARD_NAVIGATION, feature_defaults.get(CONF_DASHBOARD_NAVIGATION),
                ),
                home_buttons=not entry_is_c100x(entry),
            ),
            errors=errors,
            description_placeholders=await _async_qml_patch_description_placeholders(
                entry
            ),
        )

    async def _async_show_reconfigure_dashboard_entity_display_form(
        self,
        user_input: dict[str, Any] | None,
        feature_defaults: dict[str, Any],
        errors: dict[str, str],
    ) -> FlowResult:
        """Show reconfigure per-entity C300X display dashboard settings."""

        entry = self._get_reconfigure_entry()
        return self.async_show_form(
            step_id="reconfigure_dashboard_entity_display",
            data_schema=(
                await _async_tile_form(
                    self,
                    self._reconfigure_dashboard_input,
                    (user_input or self._reconfigure_dashboard_input).get(
                        CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES,
                        feature_defaults[CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES],
                    ),
                )
            ).schema,
            errors=errors,
            description_placeholders=await _async_qml_patch_description_placeholders(
                entry
            ),
        )

    async def _async_finish_reconfigure(
        self,
        feature_data: dict[str, Any],
    ) -> FlowResult:
        """Finish a reconfigure flow after all feature pages."""

        entry = self._get_reconfigure_entry()
        _, errors = await config_flow_auth.async_validate_entry_connection(
            self.hass, entry, self._reconfigure_connection,
        )
        if errors:
            return self._show_reconfigure_auth(errors)

        entry = self._get_reconfigure_entry()
        await self.async_set_unique_id(_reconfigure_unique_id(entry))
        self._abort_if_unique_id_mismatch()

        rotate = bool(self._reconfigure_connection.pop(CONF_ROTATE_SHARED_SECRET))
        # The start after the reload applies the Display setting.
        data_updates = {**self._reconfigure_connection, **feature_data, CONF_DISPLAY_SETTING_PENDING: True}
        keep_smartphone_ring_choice(entry, data_updates)
        if rotate:
            data_updates[CONF_SHARED_SECRET] = secrets.token_urlsafe(32)
            data_updates[CONF_EVENT_WEBHOOK_TOKEN] = secrets.token_urlsafe(32)

        return await self._async_update_reconfigured_entry(entry, data_updates, _RECONFIGURED_OPTION_KEYS)

    @staticmethod
    @callback
    def async_get_options_flow(
        config_entry: BticinoC300XConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Return the options flow."""

        return BticinoC300XOptionsFlow(config_entry)


class BticinoC300XOptionsFlow(
    ModelTextOptionsFlow, SnapshotOptionsStep, CameraQualityOptionsStep, AudioCodecOptionsStep,
    VideoResolutionOptionsStep, SpeechOptionsStep, AiOptionsStep, DisplayMenuSteps, HaDashboardPageSteps, OptionsMenuSteps,
    DevicesSteps,
    config_entries.OptionsFlow,
):
    """Handle C300X options.

    The flow opens with a menu of the settings areas. Each area is a form of
    its own and saves when it is submitted; the areas that were not opened
    keep their saved values. After saving, the menu is shown again, until
    "done" closes the dialog.
    """

    def __init__(self, config_entry: BticinoC300XConfigEntry) -> None:
        self._config_entry = config_entry
        self._connection_options: dict[str, Any] = {}
        self._feature_options: dict[str, Any] = {}
        self._dashboard_options: dict[str, Any] = {}
        self._tile_form: _TileForm | None = None

    async def async_step_init(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Show the settings areas."""

        self._page_key = None
        self._return_step = "init"
        return self.async_show_menu(
            step_id="init",
            menu_options=[*_options_menu(self._config_entry), "done"],
        )

    def _load_saved(self) -> dict[str, Any]:
        """Start the opened area from the saved settings and return them.

        Every area saves all settings, so the ones it does not show are taken
        from the entry as they are.
        """

        feature_defaults = _current_feature_options(self._config_entry)
        if not self._connection_options:
            self._connection_options = _current_connection_options(self._config_entry)
        if not self._feature_options:
            # The features form always posts whether media is enabled; without
            # it the saved setting would read as disabled.
            self._feature_options, _ = _feature_input(
                _feature_input_defaults(
                    {CONF_VIDEO_ENABLED: feature_defaults[CONF_VIDEO_ENABLED]},
                    feature_defaults,
                )
            )
        if not self._dashboard_options:
            self._dashboard_options = _dashboard_input_defaults({}, feature_defaults)
        self._note_saved_options()
        return feature_defaults

    async def async_step_connection(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Manage agent connection and token options."""

        feature_defaults = self._load_saved()
        errors: dict[str, str] = {}
        schema = _options_connection_schema(self._config_entry)
        if user_input is not None:
            connection_options, errors = _connection_input(
                user_input,
                saved=_current_connection_options(self._config_entry),
            )
            if not errors:
                _, errors = await config_flow_auth.async_validate_entry_connection(
                    self.hass, self._config_entry, connection_options,
                )
            if not errors:
                self._connection_options = connection_options
                self._connection_validated = True
                return await self._async_save_options(feature_defaults)
            schema = self.add_suggested_values_to_schema(schema, user_input)

        return self.async_show_form(
            step_id="connection",
            data_schema=schema,
            errors=errors,
        )

    async def async_step_features(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Manage integration media and audio options."""

        feature_defaults = self._load_saved()
        errors: dict[str, str] = {}
        if user_input is not None:
            feature_input = _feature_input_defaults(user_input, feature_defaults)
            feature_data, errors = _feature_input(
                feature_input, smartphone_ring_available=smartphone_ring_default(self._config_entry) is not None,
            )
            if errors:
                return self.async_show_form(
                    step_id="features",
                    data_schema=_options_features_schema(
                        self._config_entry,
                        video_enabled=bool(user_input.get(CONF_VIDEO_ENABLED, False)),
                        create_homeassistant_user=bool(
                            user_input.get(
                                CONF_CREATE_HOMEASSISTANT_USER,
                                _CREATE_HOMEASSISTANT_USER_DEFAULT,
                            )
                        ),
                        webrtc_ice_policy=_webrtc_ice_policy_or_default(
                            user_input.get(
                                CONF_WEBRTC_ICE_POLICY,
                                feature_defaults[CONF_WEBRTC_ICE_POLICY],
                            )
                        ),
                        native_two_way_audio=feature_data[CONF_NATIVE_TWO_WAY_AUDIO],
                        smartphone_ring_ha=feature_data[CONF_SMARTPHONE_RING_HA],
                    ),
                    errors=errors,
                    description_placeholders=(
                        await _async_qml_patch_description_placeholders(
                            self._config_entry
                        )
                    ),
            )
            self._feature_options = feature_data
            return await self._async_save_options(feature_defaults)

        return self.async_show_form(
            step_id="features",
            data_schema=_options_features_schema(self._config_entry),
            errors=errors,
            description_placeholders=await _async_qml_patch_description_placeholders(
                self._config_entry
            ),
        )

    async def async_step_device_activations(
        self, user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        feature_defaults = self._load_saved()
        form = await self._async_devices(
            "device_activations", _current_connection_options(self._config_entry), self._feature_options, user_input,
        )
        if form is not None:
            return form
        return await self._async_save_options(feature_defaults)

    async def async_step_dashboard(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Manage the Display patch and what the display shows besides pages."""

        if not entry_display_supported(self._config_entry):
            return self.async_abort(reason="unsupported_display")
        feature_defaults = self._load_saved()
        errors: dict[str, str] = {}
        if user_input is not None:
            self._dashboard_options = _dashboard_input_defaults(
                _dashboard_form_input(user_input),
                feature_defaults,
            )
            entry = self._config_entry
            saved = dict(entry.options)
            marked = CONF_DISPLAY_SETTING_PENDING in entry.data
            # Before the save: the start after its reload applies the setting.
            async_mark_display_setting(self.hass, entry, pending=True)
            result = await self._async_save_options(feature_defaults)
            if result.get("errors"):
                async_mark_display_setting(self.hass, entry, pending=marked)
            elif dict(entry.options) == saved:
                # Nothing was saved, so nothing reloads.
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
            return result

        return await self._async_show_options_dashboard_form(
            user_input,
            feature_defaults,
            errors,
        )

    async def async_step_dashboard_alarm(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Manage Alarmo and the quick action of the display's Alarm page."""

        feature_defaults = self._load_saved()
        saved, form = _alarm_step(self, "dashboard_alarm", self._dashboard_options, user_input)
        if form is not None:
            return form
        self._dashboard_options = saved or {}
        return await self._async_save_options(feature_defaults)

    async def async_step_dashboard_pages(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Manage the pages of the C300X display dashboard."""

        if not entry_display_supported(self._config_entry):
            return self.async_abort(reason="unsupported_display")
        feature_defaults = self._load_saved()
        errors: dict[str, str] = {}
        if user_input is not None:
            posted = user_input
            if self._page_key is not None:
                posted = single_page_post(self._dashboard_options, self._page_key, user_input)
            dashboard_input, errors = _dashboard_pages_input(self._dashboard_options, posted)
            if errors:
                return self._async_show_options_dashboard_pages_form(user_input, errors)
            self._dashboard_options = dashboard_input
            return await self._async_save_options(feature_defaults)
        return self._async_show_options_dashboard_pages_form(None, errors)

    def _async_show_options_dashboard_pages_form(
        self,
        user_input: dict[str, Any] | None,
        errors: dict[str, str],
    ) -> FlowResult:
        """Show the pages form, or the one page opened from the page list."""

        posted = user_input
        schema = _dashboard_pages_schema(self._dashboard_options, user_input)
        if self._page_key is not None:
            schema = single_page_schema(self._dashboard_options, self._page_key, user_input)
            errors = single_page_errors(self._dashboard_options, self._page_key, errors)
            if user_input is not None:
                posted = single_page_post(self._dashboard_options, self._page_key, user_input)
        return self.async_show_form(
            step_id="dashboard_pages",
            data_schema=schema,
            errors=errors,
            description_placeholders=_dashboard_pages_placeholders(
                self._dashboard_options, posted
            ),
        )

    async def async_step_dashboard_entity_display(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> FlowResult:
        """Manage per-entity display labels for C300X dashboard options."""

        if not entry_display_supported(self._config_entry):
            return self.async_abort(reason="unsupported_display")
        feature_defaults = self._load_saved()
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input = await _async_tile_entity_fields(
                self, self._dashboard_options, user_input
            )
            if errors := _tile_field_errors(self, user_input):
                return await self._async_show_options_dashboard_entity_display_form(
                    None, feature_defaults, errors
                )
            self._dashboard_options[CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES] = (
                _dashboard_input_defaults(
                    _dashboard_entity_display_input(
                        self._dashboard_options,
                        user_input,
                    ),
                    feature_defaults,
                )[CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES]
            )
            return await self._async_save_options(feature_defaults)
        return await self._async_show_options_dashboard_entity_display_form(
            user_input,
            feature_defaults,
            errors,
        )

    async def _async_save_options(
        self,
        feature_defaults: dict[str, Any],
    ) -> FlowResult:
        """Save all settings as this flow holds them.

        A setting that does not validate is reported on the dashboard form,
        which shows the fields the validation covers.
        """

        feature_data, errors = _feature_input(
            {**self._feature_options, **self._dashboard_options}
        )
        if errors:
            return await self._async_show_options_dashboard_form(
                self._dashboard_options,
                feature_defaults,
                errors,
            )
        return await self._async_store_options({**self._connection_options, **feature_data})

    async def _async_show_options_dashboard_form(
        self,
        user_input: dict[str, Any] | None,
        feature_defaults: dict[str, Any],
        errors: dict[str, str],
    ) -> FlowResult:
        """Show options C300X display dashboard settings."""

        return self.async_show_form(
            step_id="dashboard",
            data_schema=_dashboard_schema(
                str(
                    (user_input or {}).get(
                        CONF_ACTIONS_JSON,
                        _actions_json(feature_defaults[CONF_ACTIONS]),
                    )
                ),
                bool(
                    (user_input or {}).get(
                        CONF_DASHBOARD_PREVENT_RETURN,
                        feature_defaults[CONF_DASHBOARD_PREVENT_RETURN],
                    )
                ),
                default_dashboard_dynamic_homepage=_dashboard_dynamic_homepage(
                    (user_input or {}).get(
                        CONF_DASHBOARD_DYNAMIC_HOMEPAGE,
                        feature_defaults[CONF_DASHBOARD_DYNAMIC_HOMEPAGE],
                    )
                ),
                default_device_ui_enabled=bool(
                    (user_input or {}).get(
                        CONF_DEVICE_UI_ENABLED,
                        feature_defaults[CONF_DEVICE_UI_ENABLED],
                    )
                ),
                default_dashboard_navigation=(user_input or {}).get(
                    CONF_DASHBOARD_NAVIGATION, feature_defaults.get(CONF_DASHBOARD_NAVIGATION),
                ),
                home_buttons=not entry_is_c100x(self._config_entry),
            ),
            errors=errors,
            description_placeholders=await _async_qml_patch_description_placeholders(
                self._config_entry
            ),
        )

    async def _async_show_options_dashboard_entity_display_form(
        self,
        user_input: dict[str, Any] | None,
        feature_defaults: dict[str, Any],
        errors: dict[str, str],
    ) -> FlowResult:
        """Show options per-entity C300X display dashboard settings."""

        return self.async_show_form(
            step_id="dashboard_entity_display",
            data_schema=(
                await _async_tile_form(
                    self,
                    self._dashboard_options,
                    (user_input or self._dashboard_options).get(
                        CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES,
                        feature_defaults[CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES],
                    ),
                )
            ).schema,
            errors=errors,
            description_placeholders=await _async_qml_patch_description_placeholders(
                self._config_entry
            ),
        )


async def _async_probe_agent(
    hass: Any,
    connection: dict[str, Any],
    *,
    api_token: str = "",
) -> str:
    """Return reachable, auth_required, or missing for the setup agent probe."""

    try:
        await _async_agent_ready_for_setup(hass, connection, api_token=api_token)
    except C300XAgentApiAuthError:
        return "auth_required"
    except C300XAgentApiError:
        return "missing"
    return "reachable"
