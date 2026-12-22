"""Constants for the BTicino C300X integration."""

from __future__ import annotations

DOMAIN = "bticino_c300x"
# Minor version 5 schedules the one-time move from QML to the panel.
ENTRY_MINOR_VERSION = 5
CONF_PANEL_UPGRADE_PENDING = "panel_upgrade_pending"
DEFAULT_NAME = "BTicino C300X"
DATA_RUNTIME_ENTRIES = "runtime_entries"
# hass.data key of the image managers, one per entry.
DATA_STREAM_SNAPSHOTS = "stream_snapshots"

CONF_ACTIONS = "actions"
CONF_ACTIONS_JSON = "actions_json"
CONF_AGENT_TOKEN = "agent_token"
CONF_AGENT_UPDATE_PAYLOAD_PENDING = "agent_update_payload_pending"
CONF_AGENT_UPDATE_QML_PENDING = "agent_update_qml_pending"
# A new entry applies its Display setting to the device at its first start.
CONF_DISPLAY_SETTING_PENDING = "display_setting_pending"
# Display steps the agent update or install owes on the Qt 5 display: True
# with the full Display patch, False with the core hook only.
CONF_DISPLAY_FOLLOWUP_PENDING = "display_followup_pending"
# A new installation on firmware 1.7.19/2.0.2 switches to PCMU at its first start.
CONF_INSTALL_PCMU_PENDING = "install_pcmu_pending"
CONF_REINSTALL_AGENT = "reinstall_agent"
CONF_ALARM_ENTITY_ID = "alarm_entity_id"
CONF_ALARM_PAGE_ENTITY_ID = "alarm_page_entity_id"
CONF_AGENT_HOST = "agent_host"
CONF_AGENT_PORT = "agent_port"
CONF_BOOTSTRAP_INSTALL_AGENT = "bootstrap_install_agent"
CONF_BOOTSTRAP_SSH_PASSWORD = "bootstrap_ssh_password"
CONF_BOOTSTRAP_SSH_USERNAME = "bootstrap_ssh_username"
# A private key for this one install; like the password, never stored.
CONF_BOOTSTRAP_SSH_KEY = "bootstrap_ssh_key"
CONF_BOOTSTRAP_SSH_KEY_PASSPHRASE = "bootstrap_ssh_key_passphrase"
CONF_CALLBACK_BASE_URL = "callback_base_url"
CONF_CREATE_HOMEASSISTANT_USER = "create_homeassistant_user"
# Offered when media is turned on; a new entry stores the choice. An entry
# without it does not manage the Home Assistant access (entry_config).
CREATE_HOMEASSISTANT_USER_DEFAULT = True
CONF_SMARTPHONE_RING_HA = "smartphone_ring_ha"
CONF_HOMEASSISTANT_MEDIA_USER_BOOTSTRAPPED = "homeassistant_media_user_bootstrapped"
MISSED_ONLY = "smart_home_missed_only"
CONF_DASHBOARD_VISITORS = "dashboard_visitors"
CONF_DASHBOARD_PREVENT_RETURN = "dashboard_prevent_return"
CONF_DASHBOARD_ENTITIES = "dashboard_entities"
CONF_DASHBOARD_ENTITY_DISPLAY_OVERRIDES = "dashboard_entity_display_overrides"
CONF_DASHBOARD_PAGES = "dashboard_pages"
CONF_DASHBOARD_NAVIGATION = "dashboard_navigation"
DASHBOARD_NAVIGATION_PAGER = "pager"
DASHBOARD_NAVIGATION_TABS = "tabs"
CONF_DASHBOARD_STATUS_PAGE_ENABLED = "dashboard_status_page_enabled"
CONF_ENERGY_PAGE = "energy_page"
CONF_AGENDA_PAGE = "agenda_page"
CONF_LEAVE_HOME_PAGE = "leave_home_page"
CONF_SITUATIONS_PAGE = "situations_page"
CONF_HA_DASHBOARD_PAGE = "ha_dashboard_page"
CONF_DASHBOARD_DYNAMIC_HOMEPAGE = "dashboard_dynamic_homepage"
CONF_DEVICE_ACTIVATION_MODE = "device_activation_mode"
CONF_DEVICE_ACTIVATION_FLOW_ACTION = "device_activation_flow_action"
CONF_DEVICE_ACTIVATION_FLOW_TARGET = "device_activation_flow_target"
CONF_DEVICE_ACTIVATION_ITEM_ADDRESS = "device_activation_item_address"
CONF_DEVICE_ACTIVATION_ITEM_ID = "device_activation_item_id"
CONF_DEVICE_ACTIVATION_ITEM_NAME = "device_activation_item_name"
CONF_DEVICE_ACTIVATION_ITEM_TYPE = "device_activation_item_type"
CONF_DEVICE_ACTIVATIONS = "device_activations"
CONF_DEVICE_ACTIVATION_STAIR_LIGHT_P = "device_activation_stair_light_p"
CONF_DEVICE_ACTIVATION_STAIR_LIGHT_N = "device_activation_stair_light_n"
CONF_LOCAL_DOOR_EVENTS_ONLY = "local_door_events_only"
CONF_LOCAL_LIGHT_EVENTS_ONLY = "local_light_events_only"
CONF_STAIR_LIGHT_ON_TIME = "stair_light_on_time"
CONF_DEVICE_UI_ENABLED = "device_ui_enabled"
CONF_EVENT_WEBHOOK_ID = "event_webhook_id"
CONF_EVENT_WEBHOOK_TOKEN = "event_webhook_token"
CONF_FRONTEND_CARD_SETUP_DISMISSED = "frontend_card_setup_dismissed"
# The station's identity (agent device id) and its last known outdoor units,
# written by the integration itself.
CONF_STATION_ID = "station_id"
CONF_OUTDOOR_UNITS = "outdoor_units"
CONF_FRONTEND_CARD_SETUP_REPAIR_VERSION = "frontend_card_setup_repair_version"
CONF_MAINTENANCE_TOKEN = "maintenance_token"
CONF_ROTATE_SHARED_SECRET = "rotate_shared_secret"
CONF_SHARED_SECRET = "shared_secret"
CONF_VIDEO_ENABLED = "video_enabled"
# Engine and language of spoken notifications; read when one is spoken.
CONF_TTS_ENGINE = "tts_engine"
CONF_TTS_LANGUAGE = "tts_language"
SPEECH_OPTION_KEYS = (CONF_TTS_ENGINE, CONF_TTS_LANGUAGE)
# The AI area of the settings: the AI Task entity that describes a visitor
# image, and its instructions. Read when an image is described; nothing is
# sent while no entity is chosen.
CONF_AI_TASK_ENTITY = "ai_task_entity"
CONF_AI_INSTRUCTIONS = "ai_instructions"
# The speech-to-text entity that writes down what is said in a ring recording
# and in an answering-machine message. No sound is sent while none is chosen.
CONF_STT_ENTITY = "stt_entity"
AI_OPTION_KEYS = (CONF_AI_TASK_ENTITY, CONF_AI_INSTRUCTIONS, CONF_STT_ENTITY)
CONF_NATIVE_TWO_WAY_AUDIO = "native_two_way_audio"
# Level of the door station's sound toward Home Assistant (live, calls and
# ring recordings): the door level in the station's audio chip where it has
# the lever, else the same dB in the agent; the fine adjustment always in the
# agent. Whole dB.
CONF_DOOR_AUDIO_LEVEL_DB = "door_audio_level_db"
CONF_AUDIO_FINE_GAIN_DB = "audio_fine_gain_db"
# Hum filter on the door station's sound toward Home Assistant; the agent sets
# it in the audio chip of a Classe 300X for each live session. Learned adds the
# notches of the learned hum profile on every station.
CONF_HUM_FILTER = "hum_filter"
# The hum the station learned: the spacing and top of its lines, what learning
# measured and when. Written by learning, not in the options form.
CONF_HUM_PROFILE = "hum_profile"
# The level options before 3.0.0; read by nothing. Saving the options drops them
# from the options; a copy in the setup data stays, unread.
RETIRED_AUDIO_OPTION_KEYS = ("doorstation_audio_gain_db", "ring_capture_audio_gain_db")
CONF_WEBHOOK_ID = "webhook_id"
CONF_WEATHER_ENTITY_ID = "weather_entity_id"
CONF_WEBRTC_ICE_POLICY = "webrtc_ice_policy"

# One source of truth for the home-page button layout: True is the stock
# layout, False the fixed pair side by side. The form and the Display patch
# apply both read an absent key with this default. const.py has no heavy
# imports, so the runtime can read it without the config flow.
DEFAULT_DASHBOARD_DYNAMIC_HOMEPAGE = True
# "Stay on the open page": a new entry stores it off. An entry that never
# stored it reads it on (dashboard_config.configured_dashboard_prevent_return).
DEFAULT_DASHBOARD_PREVENT_RETURN = False
UNSET_DASHBOARD_PREVENT_RETURN = True
# The installed layout as the Display patch status reports it.
HOME_BUTTONS_STOCK = "stock"
HOME_BUTTONS_SIDE_BY_SIDE = "side_by_side"
HOME_BUTTONS_LAYOUTS = frozenset({HOME_BUTTONS_STOCK, HOME_BUTTONS_SIDE_BY_SIDE})
# How long a display change waits for the display to come back, over the
# agent API and over SSH alike. A Qt 5 restart cycle takes about 20 s; one that
# retries the overlay and then falls back to the stock display about three
# minutes.
DISPLAY_RESTART_WAIT_SECONDS = 180.0
DISPLAY_RESTART_POLL_SECONDS = 2.0
DEFAULT_AGENT_PORT = 8091
DEFAULT_RECONNECT_GRACE_SECONDS = 15
MAX_HOME_CALL_DURATION_SECONDS = 3600
DEFAULT_STAIR_LIGHT_P = "01"
DEFAULT_STAIR_LIGHT_N = "00"
DEFAULT_VIDEO_PORT = 6554
DEFAULT_VIDEO_STREAM_PATH = "/doorbell-video"
DOOR_AUDIO_LEVELS_DB = (0, 3, 6, 9, 12)
DEFAULT_DOOR_AUDIO_LEVEL_DB = 0
AUDIO_FINE_GAIN_DB_MIN = -10
AUDIO_FINE_GAIN_DB_MAX = 10
DEFAULT_AUDIO_FINE_GAIN_DB = 0
HUM_FILTER_OFF = "off"
HUM_FILTER_STRONG = "strong"
HUM_FILTER_LEARNED = "learned"
HUM_FILTERS = (HUM_FILTER_OFF, "mild", HUM_FILTER_STRONG, HUM_FILTER_LEARNED)
DEFAULT_HUM_FILTER = HUM_FILTER_OFF
WEBRTC_ICE_POLICY_ALL = "all"
WEBRTC_ICE_POLICY_DROP_LINK_LOCAL = "drop_link_local"
WEBRTC_ICE_POLICY_PREFER_IPV4_ULA = "prefer_ipv4_ula"
WEBRTC_ICE_POLICY_IPV4_ONLY = "ipv4_only"
WEBRTC_ICE_POLICIES = (
    WEBRTC_ICE_POLICY_ALL,
    WEBRTC_ICE_POLICY_DROP_LINK_LOCAL,
    WEBRTC_ICE_POLICY_PREFER_IPV4_ULA,
    WEBRTC_ICE_POLICY_IPV4_ONLY,
)
# Default drops the rotating global/SLAAC IPv6 and link-local candidates that
# tend to win ICE and then stall (freezing the stream a few seconds after
# start), while keeping IPv4 and stable local ULA IPv6 so IPv6-local setups
# still connect. TURN relay is never dropped, so cloud fallback survives.
DEFAULT_WEBRTC_ICE_POLICY = WEBRTC_ICE_POLICY_PREFER_IPV4_ULA
DASHBOARD_ENTITY_NAME_DISPLAY_FRIENDLY_NAME = "friendly_name"
DASHBOARD_ENTITY_NAME_DISPLAY_ENTITY_ID = "entity_id"
DASHBOARD_ENTITY_NAME_DISPLAY_CUSTOM = "custom"
DASHBOARD_ENTITY_NAME_DISPLAY_OPTIONS = (
    DASHBOARD_ENTITY_NAME_DISPLAY_FRIENDLY_NAME,
    DASHBOARD_ENTITY_NAME_DISPLAY_ENTITY_ID,
    DASHBOARD_ENTITY_NAME_DISPLAY_CUSTOM,
)
DASHBOARD_ENTITY_SECONDARY_INFO_STATE = "state"
DASHBOARD_ENTITY_SECONDARY_INFO_ENTITY_ID = "entity_id"
DASHBOARD_ENTITY_SECONDARY_INFO_LAST_CHANGED = "last_changed"
DASHBOARD_ENTITY_SECONDARY_INFO_LAST_UPDATED = "last_updated"
DASHBOARD_ENTITY_SECONDARY_INFO_NONE = "none"
DASHBOARD_ENTITY_SECONDARY_INFO_OPTIONS = (
    DASHBOARD_ENTITY_SECONDARY_INFO_STATE,
    DASHBOARD_ENTITY_SECONDARY_INFO_ENTITY_ID,
    DASHBOARD_ENTITY_SECONDARY_INFO_LAST_CHANGED,
    DASHBOARD_ENTITY_SECONDARY_INFO_LAST_UPDATED,
    DASHBOARD_ENTITY_SECONDARY_INFO_NONE,
)
FRONTEND_CARD_SETUP_REPAIR_VERSION = "entrance-camera-cards-v1"
STAIR_LIGHT_ADDRESS_PATTERN = r"^[0-9#]{1,16}$"
DEVICE_ACTIVATION_ADDRESS_PATTERN = r"^[0-9#]{1,31}$"
ACTIVATION_ID_PATTERN = r"^[A-Za-z0-9_-]{1,32}$"
DEVICE_ACTIVATION_MODE_AUTO = "automatic"
DEVICE_ACTIVATION_MODE_MANUAL = "manual"
DEVICE_ACTIVATION_MODES = (
    DEVICE_ACTIVATION_MODE_AUTO,
    DEVICE_ACTIVATION_MODE_MANUAL,
)
DEVICE_ACTIVATION_FLOW_ACTION_ADD = "add"
DEVICE_ACTIVATION_FLOW_ACTION_DONE = "done"
DEVICE_ACTIVATION_FLOW_ACTION_EDIT = "edit"
DEVICE_ACTIVATION_FLOW_ACTION_REMOVE = "remove"
SMARTPHONE_FORWARDING_MODE_ENABLED = "enabled"
SMARTPHONE_FORWARDING_MODE_HOME_ASSISTANT = "homeassistant"
SMARTPHONE_FORWARDING_MODE_BLOCKED = "blocked"
SMARTPHONE_FORWARDING_STATE_UNPROVISIONED = "unprovisioned"
SMARTPHONE_FORWARDING_MODES = (
    SMARTPHONE_FORWARDING_MODE_ENABLED,
    SMARTPHONE_FORWARDING_MODE_HOME_ASSISTANT,
    SMARTPHONE_FORWARDING_MODE_BLOCKED,
)
SMARTPHONE_FORWARDING_STATES = (
    *SMARTPHONE_FORWARDING_MODES,
    SMARTPHONE_FORWARDING_STATE_UNPROVISIONED,
)

HEADER_SHARED_SECRET = "X-Bticino-C300X-Secret"
HEADER_EVENT_TOKEN = "X-Bticino-C300X-Event-Token"
HEADER_MAINTENANCE_TOKEN = "X-Bticino-C300X-Maintenance-Token"
EVENT_AGENT_EVENT_RECEIVED = f"{DOMAIN}_agent_event_received"

DASHBOARD_ACTION_DOMAIN = "c300x"
DASHBOARD_ENTITY_ANSWERING_MACHINE = "answering_machine"
DASHBOARD_ENTITY_DOOR_UNLOCK = "door_unlock"
DASHBOARD_ENTITY_STAIR_LIGHT = "stair_light"
SIGNAL_CONNECTION_STATE_CHANGED = f"{DOMAIN}_connection_state_changed"
SIGNAL_SYSTEM_METRICS_CHANGED = f"{DOMAIN}_system_metrics_changed"
# The agent's video.view_changed: a state push for the cameras, no bus event.
SIGNAL_VIEW_CHANGED = f"{DOMAIN}_video_view_changed"
SIGNAL_VIDEO_MESSAGES_CHANGED = f"{DOMAIN}_video_messages_changed"
SIGNAL_MEMOS_CHANGED = f"{DOMAIN}_memos_changed"
SIGNAL_SETTING_STATE = f"{DOMAIN}_setting_state"
SIGNAL_QML_PATCH_CHANGED = f"{DOMAIN}_qml_patch_changed"
SIGNAL_AGENT_INFO_CHANGED = f"{DOMAIN}_agent_info_changed"
# The panel program the agent reported in its RAM changed.
SIGNAL_PANEL_HELD_CHANGED = f"{DOMAIN}_panel_held_changed"
SIGNAL_FORWARDING_CHANGED = f"{DOMAIN}_forwarding_changed"
SIGNAL_ACCESSORY_CAMERAS = f"{DOMAIN}_accessory_cameras"

SERVICE_ACTIVATE_DOORBELL_VIDEO = "activate_doorbell_video"
SERVICE_ANSWER_CALL = "answer_call"
SERVICE_HANGUP_CALL = "hangup_call"
SERVICE_REPLY_TO_CALL = "reply_to_call"
SERVICE_CAPTURE_DOORBELL_CALL = "capture_doorbell_call"
SERVICE_EVALUATE_RING_ANALYSIS = "evaluate_ring_analysis"
SERVICE_START_HOME_CALL = "start_home_call"
SERVICE_STOP_HOME_CALL = "stop_home_call"
SERVICE_PLAY_MESSAGE = "play_message"
SERVICE_WRITE_TEXT_MEMO = "write_text_memo"

ALARM_DOMAIN = "alarm_control_panel"
WEATHER_DOMAIN = "weather"
ALARM_COMMAND_TO_SERVICE = {
    "arm_away": "alarm_arm_away",
    "arm_home": "alarm_arm_home",
    "arm_night": "alarm_arm_night",
    "arm_custom_bypass": "alarm_arm_custom_bypass",
    "arm_vacation": "alarm_arm_vacation",
    "disarm": "alarm_disarm",
}

# The agent capability of the Smart Home panel (native_agent, panel routes).
# A top-level boolean of the agent capabilities.
PANEL_CAPABILITY = "smart_home_panel"
