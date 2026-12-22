#ifndef C300X_HTTP_RUNTIME_H
#define C300X_HTTP_RUNTIME_H

#include "c300x_agent.h"
#include "activations.h"
#include "activation_discovery.h"
#include "http_calls.h"
#include "subscription_events.h"
#include "callback_queue.h"
#include "memo_led.h"
#include "floor_bell.h"
#include "recent_events.h"
#include "message_store.h"
#include "ui_events.h"
#include "touch_tone.h"
#include "c100x_gui_presence.h"
#include "http_c100x_display.h"
#include "display_alerts.h"
#include "http_clients.h"
#include "http_file_transfers.h"
#include "ringer_control.h"
#include "http_announce.h"
#include "http_mic_capture.h"
#include "http_livecam.h"
#include "openwebnet_async.h"
#include "http_request.h"
#include "system_metrics_monitor.h"
#include "setting_state.h"
#include "local_action_events.h"
#include "mqtt_bridge.h"
#include "http_media_actions.h"
#include "audio_codec.h"
#include "video_rtsp.h"

/* Owned by the HTTP event loop. Handlers borrow it for the current request. */
#define C300X_MAX_SUBSCRIPTIONS 4
#define C300X_MAX_PATH_JSON_LEN ((C300X_MAX_PATH_LEN * 6) + 1)
#define C300X_TOKEN_FINGERPRINT_LEN 32
#define C300X_UI_LISTEN_HOST "127.0.0.1"
#define C300X_FLEXISIP_INIT_SCRIPT "/etc/init.d/flexisipsh"
#define C300X_FLEXISIP_INIT_BACKUP "/etc/init.d/flexisipsh_bak"
#define C300X_FLEXISIP_RESTART_MARKER "/tmp/flexisip_restarted"
#define C300X_LARGE_RESPONSE_SIZE 32768

struct agent_runtime {
    const struct c300x_config *config;
    struct c300x_call_hub calls;
    struct subscription subscriptions[C300X_MAX_SUBSCRIPTIONS];
    int subscription_count;
    unsigned long callback_generation;
    struct c300x_callback_queue *callbacks;
    struct c300x_callback_queue *display_callbacks;
    int display_client_fd;
    int home_assistant_connected_this_run;
    time_t home_assistant_last_seen_at;
    time_t home_assistant_last_seen_monotonic;
    long long home_assistant_request_ms;
    int display_bridge_registered;
    struct c300x_memo_led memo_led;
    struct c300x_floor_bell floor_bell;
    int display_bridge_disabled;
    char display_bridge_webhook_url[C300X_MAX_URL_LEN];
    char display_bridge_shared_secret[C300X_MAX_TOKEN_LEN];
    unsigned long agent_write_count;
    unsigned long loop_iterations;
    unsigned long poll_wakeups;
    unsigned long accepted_clients;
    long long start_monotonic_ms;
    time_t last_write_at;
    int last_poll_timeout_ms;
    int last_poll_count;
    char last_write_reason[128];
    char last_write_class[32];
    char last_wake_reason[64];
    char qml_patch_last_action[32];
    char audio_codec_running_state[C300X_AUDIO_CODEC_STATE_LEN];
    struct c300x_recent_events recent_events;
    unsigned long long event_sequence;
    struct c300x_video *video;
    struct voicemail_runtime voicemail;
    struct voicemail_runtime text_memos;
    struct voicemail_runtime voice_memos;
    struct c300x_ui_events ui_events;
    struct c300x_touch_tone touch_tone;
    struct c100x_gui_presence c100x_presence;
    struct c100x_activation c100x_activation;
    struct c300x_display_alerts display_alerts;
    struct c300x_http_clients http_clients;
    struct c300x_http_file_transfers file_transfers;
    struct c300x_ringer_control ringer_control;
    struct c300x_http_maintenance maintenance;
    struct c300x_announce announce;
    struct c300x_mic_capture mic;
    struct c300x_livecam livecam;
    struct c300x_openwebnet_async openwebnet;
    struct c300x_video_control video_control;
    struct c300x_request_queue request_queue;
    int config_write_waits;
    struct c300x_system_metrics_monitor metrics;
    struct c300x_setting_state forwarding_state;
    unsigned ring_route_revision;
    int ring_forwarding_refresh;
    struct c300x_setting_state ringer_muted_state;
    struct c300x_setting_state ringer_volume_state;
    struct c300x_local_action_events local_action_events;
    int network_online;
    time_t network_checked_at;
    struct c300x_mqtt mqtt;
    struct c300x_activation_discovery activation_discovery;
};

int config_write_waits(struct agent_runtime *runtime, int client_fd);
void send_response_too_large(int client_fd);
void send_maintenance_unauthorized(int client_fd);
void fnv1a64_fingerprint(const char *value, char *output, size_t output_len);
void record_agent_write(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const char *write_class,
    const char *reason
);
int address_is_valid(const char *value);
char *allocate_response_buffer(int client_fd, size_t size);
int ui_event_notify(struct agent_runtime *runtime, const char *topic);
int dispatch_event(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const char *event_type,
    const char *data_json,
    int ttl_seconds
);
void dispatch_event_snapshot(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const char *event_type,
    const char *data_json,
    int ttl_seconds
);
void send_json(int client_fd, int status, const char *reason, const char *body);
void send_device_error(int client_fd, const char *error);

#endif
