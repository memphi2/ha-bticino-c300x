#include "http_runtime.h"
#include "http_messages.h"
#include "http_mqtt_settings.h"
#include "http_video_status.h"
#include "http_update.h"
#include "http_settings.h"
#include "activations.h"
#include "http_activations.h"
#include "agent_update.h"
#include "c300x_agent.h"
#include "device_detect.h"
#include "device_user.h"
#include "c100x_gui_presence.h"
#include "http_c100x_display.h"
#include "http_overlay_reboot.h"
#include "overlay_takeover.h"
#include "http_ui_preferences.h"
#include "capabilities.h"
#include "callback_queue.h"
#include "subscription_events.h"
#include "qml_recovery.h"
#include "http_identity.h"
#include "http_device_user.h"
#include "wlan_filter.h"
#include "http_service_commands.h"
#include "http_setup_page.h"
#include "http_audio_codec.h"
#include "http_camera_quality.h"
#include "media_local_high.h"
#include "http_announce.h"
#include "http_mic_capture.h"
#include "http_livecam.h"
#include "http_panel.h"
#include "dashboard_touch.h"
#include "dashboard_media.h"
#include "camera_quality.h"
#include "camera_update_guard.h"
#include "display_callback.h"
#include "event_payload.h"
#include "file_io.h"
#include "firmware_version.h"
#include "http_util.h"
#include "http_auth.h"
#include "station_inventory.h"
#include "http_request.h"
#include "http_response.h"
#include "http_clients.h"
#include "http_media_actions.h"
#include "http_ring_status.h"
#include "http_calls.h"
#include "picture_worker.h"
#include "openwebnet_async.h"
#include "http_file_transfers.h"
#include "http_callback.h"
#include "https_client.h"
#include "json_util.h"
#include "local_action_events.h"
#include "audio_codec.h"
#include "answering_scope.h"
#include "device_profile.h"
#include "memo_led.h"
#include "floor_bell.h"
#include "media_bridge.h"
#include "mdns.h"
#include "mqtt_bridge.h"
#include "recent_events.h"
#include "ringer_control.h"
#include "ringer_protocol.h"
#include "sha256.h"
#include "smartphone_forwarding.h"
#include "string_util.h"
#include "system_metrics.h"
#include "system_metrics_monitor.h"
#include "self_test.h"
#include "signal_wakeup.h"
#include "time_util.h"
#include "ui_homeassistant.h"
#include "ui_status.h"
#include "ui_events.h"
#include "touch_tone.h"
#include "http_busy_tone.h"
#include "http_wifi.h"
#include "wifi_worker.h"
#include "setting_state.h"
#include "display_alerts.h"
#include "brightness.h"
#include "video_audio_settings.h"
#include "http_hum_learn.h"
#include "hum_learn.h"
#include "video_rtsp.h"
#include "firewall_routes.h"
#include "overlay.h"
#include "detached_command.h"
#include "http_origin.h"
#include <arpa/inet.h>
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <ifaddrs.h>
#include <limits.h>
#include <netdb.h>
#include <net/if.h>
#include <netinet/in.h>
#include <poll.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>
#define C300X_NETWORK_ONLINE_RECHECK_SECONDS 5
#define C300X_NETWORK_OFFLINE_RECHECK_SECONDS 30
/* Longer than _ALARM_STATE_CHANGE_TIMEOUT_SECONDS of the integration, shorter than the 10 s of the alarm page. */
#define ALARM_COMMAND_TIMEOUT_MS 7000
enum listener_kind {
    LISTENER_API = C300X_HTTP_KIND_API,
    LISTENER_UI = C300X_HTTP_KIND_UI
};

struct listener {
    int fd;
    enum listener_kind kind;
};
static volatile sig_atomic_t shutdown_requested = 0;
static void handle_shutdown_signal(int signo)
{
    (void)signo;
    shutdown_requested = 1;
    c300x_signal_wakeup_notify();
}

static void send_openwebnet_refusal(int client_fd, const char *error)
{
    char body[96];

    snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"%s\"}\n", error);
    send_json(client_fd, 502, "Bad Gateway", body);
}

/* What an automatic restart must not cut off (station_busy.h). */
static struct c300x_station_activity station_activity(struct agent_runtime *runtime)
{
    return (struct c300x_station_activity){&runtime->calls, runtime->video, &runtime->announce,
        &runtime->maintenance, &runtime->mic, runtime->announce.door_events};
}
/* A handler that is about to replace the configuration asks this once it has
 * admitted its request, before it does anything. Nonzero: it returns at once.
 * While either worker has a job that is not this request's, the write is not
 * answered and runs again later: the worker may read the configuration
 * meanwhile, and the job's request, if it is not answered yet, runs again too;
 * both must find the configuration the job started with. A write whose caller has closed the connection, also only its
 * sending side, is not applied, whether it was held or not. */
int config_write_waits(struct agent_runtime *runtime, int client_fd)
{
    if (c300x_openwebnet_caller_left(client_fd)) {
        send_openwebnet_refusal(client_fd, "client_gone");
        return 1;
    }
    runtime->config_write_waits = c300x_request_worker_owned_by_other(&runtime->openwebnet.worker, client_fd)
        || c300x_request_worker_owned_by_other(&runtime->video_control.worker, client_fd);
    return runtime->config_write_waits;
}
void send_response_too_large(int client_fd) { send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"response_too_large\"}\n"); }
void send_maintenance_unauthorized(int client_fd) { send_json(client_fd, 403, "Forbidden", "{\"ok\":false,\"error\":\"maintenance_unauthorized\"}\n"); }
static void send_loopback_required(int client_fd) { send_json(client_fd, 403, "Forbidden", "{\"ok\":false,\"error\":\"loopback_required\"}\n"); }
static void send_homeassistant_unavailable(int client_fd) { send_json(client_fd, 502, "Bad Gateway", "{\"ok\":false,\"error\":\"homeassistant_unavailable\"}\n"); }
static void handle_ui_homeassistant(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
);
static void handle_ui_action(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
);
static void handle_ui_alarm_command(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
);
static void mark_home_assistant_callback_seen(struct agent_runtime *runtime, time_t now);
static int has_matching_subscription(
    const struct agent_runtime *runtime,
    const char *event_type
);
static int system_metrics_monitor_active(const struct c300x_config *config);
static int event_requests_metrics_refresh(const char *event_type);
static int runtime_network_online(struct agent_runtime *runtime, time_t now);
static void system_metrics_dispatch_now(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    time_t now
);
static int validate_alarm_command(const char *value)
{
    return strcmp(value, "arm_away") == 0
        || strcmp(value, "arm_home") == 0
        || strcmp(value, "arm_night") == 0
        || strcmp(value, "arm_custom_bypass") == 0
        || strcmp(value, "arm_vacation") == 0
        || strcmp(value, "disarm") == 0;
}

static int validate_alarm_code(const char *value)
{
    size_t len = strlen(value);

    if (len == 0 || len > 32) {
        return 0;
    }
    for (size_t index = 0; index < len; index++) {
        if (!isdigit((unsigned char)value[index])) {
            return 0;
        }
    }
    return 1;
}

static int display_bridge_runtime_active(const struct agent_runtime *runtime)
{
    return runtime != NULL
        && runtime->display_bridge_registered
        && runtime->display_bridge_webhook_url[0] != '\0'
        && runtime->display_bridge_shared_secret[0] != '\0';
}

static int display_bridge_runtime_disabled(const struct agent_runtime *runtime)
{
    return runtime != NULL && runtime->display_bridge_disabled;
}

void fnv1a64_fingerprint(const char *value, char *output, size_t output_len)
{
    unsigned long long hash = 1469598103934665603ULL;
    const unsigned char *ptr = (const unsigned char *)value;

    while (*ptr != '\0') {
        hash ^= (unsigned long long)*ptr++;
        hash *= 1099511628211ULL;
    }
    snprintf(output, output_len, "fnv1a64:%016llx", hash);
}

static void display_bridge_callback_fingerprint(
    int enabled,
    const char *webhook_url,
    const char *shared_secret,
    char *output,
    size_t output_len
)
{
    char material[C300X_MAX_URL_LEN + C300X_MAX_TOKEN_LEN + 16];

    snprintf(
        material,
        sizeof(material),
        "%d\n%s\n%s",
        enabled ? 1 : 0,
        enabled ? webhook_url : "",
        enabled ? shared_secret : ""
    );
    fnv1a64_fingerprint(material, output, output_len);
}

static void runtime_set_wake_reason(struct agent_runtime *runtime, const char *reason)
{
    if (runtime == NULL || reason == NULL || reason[0] == '\0') {
        return;
    }
    snprintf(runtime->last_wake_reason, sizeof(runtime->last_wake_reason), "%s", reason);
}

static int count_open_fds(void)
{
    int count = 0;
    DIR *dir = opendir("/proc/self/fd");
    struct dirent *entry;

    if (dir == NULL) {
        return -1;
    }
    while ((entry = readdir(dir)) != NULL) {
        if (strcmp(entry->d_name, ".") == 0 || strcmp(entry->d_name, "..") == 0) {
            continue;
        }
        count++;
    }
    closedir(dir);
    return count;
}

void record_agent_write(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const char *write_class,
    const char *reason
)
{
    char write_class_json[C300X_JSON_QUOTED_LEN(sizeof(runtime->last_write_class))];
    char reason_json[C300X_JSON_QUOTED_LEN(sizeof(runtime->last_write_reason))];
    char qml_patch_last_action_json[C300X_JSON_QUOTED_LEN(sizeof(runtime->qml_patch_last_action))];
    char data[1536];

    if (runtime == NULL) {
        return;
    }
    runtime->agent_write_count++;
    runtime->last_write_at = time(NULL);
    c300x_copy_string(runtime->last_write_class, sizeof(runtime->last_write_class), write_class);
    c300x_copy_string(runtime->last_write_reason, sizeof(runtime->last_write_reason), reason);
    if (strcmp(write_class, "qml_patch") == 0) {
        c300x_copy_string(runtime->qml_patch_last_action, sizeof(runtime->qml_patch_last_action), reason);
    }
    if (config == NULL) {
        return;
    }
    if (!has_matching_subscription(runtime, "agent.diagnostics_changed")) {
        return;
    }
    c300x_json_string(runtime->last_write_class, write_class_json, sizeof(write_class_json));
    c300x_json_string(runtime->last_write_reason, reason_json, sizeof(reason_json));
    c300x_json_string(
        runtime->qml_patch_last_action,
        qml_patch_last_action_json,
        sizeof(qml_patch_last_action_json)
    );
    if (
        snprintf(
            data,
            sizeof(data),
            "{\"agent_write_count\":%lu,\"last_write_at\":%ld,\"last_write_class\":%s,\"last_write_reason\":%s,\"qml_patch_last_action\":%s}",
            runtime->agent_write_count,
            (long)runtime->last_write_at,
            write_class_json,
            reason_json,
            qml_patch_last_action_json
        ) >= (int)sizeof(data)
    ) {
        return;
    }
    dispatch_event(config, runtime, "agent.diagnostics_changed", data, 30);
}

static void maintenance_record_write(void *context, const char *write_class, const char *reason)
{
    struct agent_runtime *runtime = context;
    record_agent_write(runtime->config, runtime, write_class, reason);
}

static int display_bridge_active(
    const struct c300x_config *config,
    const struct agent_runtime *runtime
)
{
    (void)config;
    return display_bridge_runtime_active(runtime);
}

static const char *display_bridge_webhook_url(
    const struct c300x_config *config,
    const struct agent_runtime *runtime
)
{
    (void)config;
    if (display_bridge_runtime_active(runtime)) {
        return runtime->display_bridge_webhook_url;
    }
    return "";
}

static const char *display_bridge_shared_secret(
    const struct c300x_config *config,
    const struct agent_runtime *runtime
)
{
    (void)config;
    if (display_bridge_runtime_active(runtime)) {
        return runtime->display_bridge_shared_secret;
    }
    return "";
}

static void perform_display_callback(struct c300x_callback_job *job)
{
    job->ok = c300x_display_post(job->url, job->token, job->timeout_ms,
        job->payload, job->response, job->response_len);
}

static void forward_to_homeassistant_within(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const char *body,
    int timeout_ms
)
{
    if (!runtime_network_online(runtime, c300x_monotonic_seconds())) {
        send_homeassistant_unavailable(client_fd);
        return;
    }
    /* One outstanding display request, no queued physical actions or retries.
       Its worker never accesses runtime or a client socket. */
    if (runtime->display_client_fd >= 0) {
        send_json(client_fd, 503, "Service Unavailable", "{\"ok\":false,\"error\":\"display_command_pending\"}\n");
        return;
    }
    if (runtime->display_callbacks == NULL) {
        runtime->display_callbacks = c300x_callback_queue_create();
    }
    struct c300x_callback_job *job = calloc(1, sizeof(*job));
    if (job == NULL) {
        send_homeassistant_unavailable(client_fd);
        return;
    }
    job->perform = perform_display_callback;
    job->response_len = C300X_LARGE_RESPONSE_SIZE;
    job->response = calloc(1, job->response_len);
    snprintf(job->url, sizeof(job->url), "%s", display_bridge_webhook_url(config, runtime));
    snprintf(job->token, sizeof(job->token), "%s", display_bridge_shared_secret(config, runtime));
    job->timeout_ms = timeout_ms;
    job->queued_at = c300x_system_metrics_monotonic_ms();
    if (strlen(body) >= sizeof(job->payload)) {
        c300x_callback_job_free(job);
        send_response_too_large(client_fd);
        return;
    }
    snprintf(job->payload, sizeof(job->payload), "%s", body);
    if (job->response == NULL || !c300x_callback_queue_submit(runtime->display_callbacks, job)) {
        c300x_callback_job_free(job);
        send_homeassistant_unavailable(client_fd);
        return;
    }
    runtime->display_client_fd = client_fd;
}

static void forward_to_homeassistant(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const char *body
)
{
    forward_to_homeassistant_within(client_fd, config, runtime, body, config->home_assistant_request_timeout_ms);
}

static void finish_display_callback(struct agent_runtime *runtime)
{
    struct c300x_callback_job *job = c300x_callback_queue_take(runtime->display_callbacks);
    if (job == NULL) {
        return;
    }
    int client_fd = runtime->display_client_fd;
    runtime->display_client_fd = -1;
    int current = display_bridge_active(runtime->config, runtime)
        && strcmp(job->url, display_bridge_webhook_url(runtime->config, runtime)) == 0
        && strcmp(job->token, display_bridge_shared_secret(runtime->config, runtime)) == 0;
    if (job->ok && current) {
        mark_home_assistant_callback_seen(runtime, time(NULL));
        send_json(client_fd, 200, "OK", job->response);
    } else {
        send_homeassistant_unavailable(client_fd);
    }
    close_agent_socket(client_fd);
    c300x_callback_job_free(job);
}

static void mark_home_assistant_callback_seen(struct agent_runtime *runtime, time_t now)
{
    if (runtime == NULL) {
        return;
    }
    runtime->home_assistant_connected_this_run = 1;
    runtime->home_assistant_last_seen_at = now;
    runtime->home_assistant_last_seen_monotonic = c300x_monotonic_seconds();
}

int address_is_valid(const char *value)
{
    size_t len = strlen(value);
    if (len == 0 || len >= C300X_MAX_ADDRESS_LEN) {
        return 0;
    }
    for (size_t index = 0; index < len; index++) {
        if (!isdigit((unsigned char)value[index]) && value[index] != '#') {
            return 0;
        }
    }
    return 1;
}

static int client_is_loopback(int client_fd)
{
    struct sockaddr_storage address;
    socklen_t address_len = sizeof(address);

    if (getpeername(client_fd, (struct sockaddr *)&address, &address_len) != 0) {
        return 0;
    }
    if (address.ss_family == AF_INET) {
        const struct sockaddr_in *inet_address = (const struct sockaddr_in *)&address;
        return (ntohl(inet_address->sin_addr.s_addr) & 0xff000000U) == 0x7f000000U;
    }
    if (address.ss_family == AF_INET6) {
        const struct sockaddr_in6 *inet6_address = (const struct sockaddr_in6 *)&address;
        static const unsigned char loopback[16] = {
            0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1
        };
        return memcmp(&inet6_address->sin6_addr, loopback, sizeof(loopback)) == 0;
    }
    return 0;
}

char *allocate_response_buffer(int client_fd, size_t size)
{
    char *buffer = calloc(1, size);

    if (buffer == NULL) {
        send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"out_of_memory\"}\n");
    }
    return buffer;
}

static void ui_event_send_json(
    int client_fd,
    int status,
    const char *reason,
    const char *body,
    void *ctx
)
{
    (void)ctx;
    send_json(client_fd, status, reason, body);
}

int ui_event_notify(struct agent_runtime *runtime, const char *topic)
{
    return c300x_ui_events_notify(&runtime->ui_events, topic, ui_event_send_json, NULL);
}

static void handle_ui_events_status(int client_fd, const struct agent_runtime *runtime)
{
    char body[224];

    c300x_ui_events_status_json(&runtime->ui_events, body, sizeof(body));
    send_json(client_fd, 200, "OK", body);
}

static int handle_ui_events_next(
    int client_fd,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    char since_text[32];
    char topics[C300X_UI_EVENT_FILTER_LEN];
    char filter[C300X_UI_EVENT_FILTER_LEN];
    char *end = NULL;
    unsigned long since = 0;

    if (
        query_param_value(request->query, "since", since_text, sizeof(since_text))
        && since_text[0] != '\0'
    ) {
        errno = 0;
        since = strtoul(since_text, &end, 10);
        if (errno != 0 || end == since_text || (end != NULL && *end != '\0')) {
            send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_revision\"}\n");
            return 1;
        }
    }
    query_param_value(request->query, "topics", topics, sizeof(topics));
    if (!c300x_ui_events_filter(topics, filter, sizeof(filter))) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_topics\"}\n");
        return 1;
    }
    int overflowed = 0;
    int handled = c300x_ui_events_next(
        &runtime->ui_events,
        client_fd,
        since,
        filter,
        ui_event_send_json,
        NULL,
        &overflowed
    );
    if (overflowed) {
        runtime_set_wake_reason(runtime, "ui_event_overflow");
    }
    return handled;
}

static void dispatch_subscription_snapshots(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct subscription *subscription
)
{
    if (subscription_matches_event(subscription, "answering_machine.messages_changed")) {
        voicemail_event_dispatch_snapshot(config, runtime, 1);
    }
    if (subscription_matches_event(subscription, "memos.changed")) {
        memos_event_dispatch_snapshot(config, runtime, 1);
    }
}

static void subscription_token_fingerprint(
    const char *token,
    char *output,
    size_t output_len
)
{
    fnv1a64_fingerprint(token, output, output_len);
}

static int queue_callback(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    struct subscription *subscription,
    const char *event_json,
    const char *event_type
)
{
    struct c300x_callback_job *job = calloc(1, sizeof(*job));
    if (job == NULL) {
        subscription->last_ok = 0;
        subscription->last_http_status = 0;
        subscription->last_error = "callback_out_of_memory";
        return 0;
    }
    snprintf(job->url, sizeof(job->url), "%s", subscription->callback_url);
    snprintf(job->token, sizeof(job->token), "%s", subscription->token);
    snprintf(job->subscription_id, sizeof(job->subscription_id), "%s", subscription->id);
    snprintf(job->payload, sizeof(job->payload), "%s", event_json);
    snprintf(job->event_type, sizeof(job->event_type), "%s", event_type);
    job->generation = runtime->callback_generation;
    job->timeout_ms = config->callback_timeout_ms;
    job->queued_at = c300x_system_metrics_monotonic_ms();
    job->has_metrics = strcmp(event_type, "system.metrics_changed") == 0;
    if (job->has_metrics) {
        job->metrics = runtime->metrics.last;
    }
    if (!c300x_callback_queue_submit(runtime->callbacks, job)) {
        free(job);
        subscription->last_ok = 0;
        subscription->last_http_status = 0;
        subscription->last_error = "callback_queue_full";
        return 0;
    }
    return 1;
}

static void apply_callback_results(struct agent_runtime *runtime, time_t now)
{
    struct c300x_callback_job *job;
    while ((job = c300x_callback_queue_take(runtime->callbacks)) != NULL) {
        if (job->generation == runtime->callback_generation) {
            for (int i = 0; i < runtime->subscription_count; i++) {
                struct subscription *subscription = &runtime->subscriptions[i];
                if (strcmp(subscription->id, job->subscription_id) != 0) {
                    continue;
                }
                subscription->last_ok = job->ok;
                subscription->last_http_status = job->http_status;
                subscription->last_error = job->error;
                if (subscription->last_ok) {
                    mark_home_assistant_callback_seen(runtime, now);
                    c300x_utc_now(subscription->last_delivered_at, sizeof(subscription->last_delivered_at));
                    if (job->has_metrics) {
                        c300x_system_metrics_monitor_delivered_sample(&runtime->metrics, &job->metrics, now);
                    }
                }
            }
        }
        free(job);
    }
}

static void handle_subscriptions_get(int client_fd, const struct agent_runtime *runtime)
{
    char body[8192];
    size_t used = 0;

    if (!c300x_appendf(body, sizeof(body), &used, "{\"ok\":true,\"subscriptions\":[")) {
        send_response_too_large(client_fd);
        return;
    }
    for (int index = 0; index < runtime->subscription_count && used < sizeof(body); index++) {
        const struct subscription *subscription = &runtime->subscriptions[index];
        char id[C300X_JSON_QUOTED_LEN(sizeof(subscription->id))];
        char callback_url[C300X_JSON_QUOTED_LEN(sizeof(subscription->callback_url))];
        char token_fingerprint[C300X_TOKEN_FINGERPRINT_LEN];
        char token_fingerprint_json[C300X_JSON_QUOTED_LEN(C300X_TOKEN_FINGERPRINT_LEN)];
        char last_event_type[C300X_JSON_QUOTED_LEN(sizeof(subscription->last_event_type))];
        char last_delivered_at[C300X_JSON_QUOTED_LEN(sizeof(subscription->last_delivered_at))];

        subscription_token_fingerprint(subscription->token, token_fingerprint, sizeof(token_fingerprint));
        c300x_json_string(subscription->id, id, sizeof(id));
        c300x_json_string(subscription->callback_url, callback_url, sizeof(callback_url));
        c300x_json_string(token_fingerprint, token_fingerprint_json, sizeof(token_fingerprint_json));
        c300x_json_string(subscription->last_event_type, last_event_type, sizeof(last_event_type));
        c300x_json_string(subscription->last_delivered_at, last_delivered_at, sizeof(last_delivered_at));
        if (!c300x_appendf(
            body,
            sizeof(body),
            &used,
            "%s{\"id\":%s,\"callback_url\":%s,\"token_fingerprint\":%s,\"events\":[",
            index == 0 ? "" : ",",
            id,
            callback_url,
            token_fingerprint_json
        )) {
            send_response_too_large(client_fd);
            return;
        }
        for (int event_index = 0; event_index < subscription->event_count && used < sizeof(body); event_index++) {
            char event_type[C300X_JSON_QUOTED_LEN(C300X_EVENT_NAME_SIZE)];
            c300x_json_string(subscription_event(subscription, event_index), event_type, sizeof(event_type));
            if (!c300x_appendf(
                body,
                sizeof(body),
                &used,
                "%s%s",
                event_index == 0 ? "" : ",",
                event_type
            )) {
                send_response_too_large(client_fd);
                return;
            }
        }
        if (!c300x_appendf(
            body,
            sizeof(body),
            &used,
            "],\"last_delivery\":{\"ok\":%s,\"event_type\":%s,\"delivered_at\":%s,\"http_status\":%ld,\"error\":\"%s\"}}",
            subscription->last_ok ? "true" : "false",
            last_event_type,
            last_delivered_at,
            subscription->last_http_status,
            subscription->last_error != NULL ? subscription->last_error : ""
        )) {
            send_response_too_large(client_fd);
            return;
        }
    }
    if (!c300x_appendf(body, sizeof(body), &used, "]}\n")) {
        send_response_too_large(client_fd);
        return;
    }
    send_json(client_fd, 200, "OK", body);
}

static void handle_recent_events_get(int client_fd, const struct agent_runtime *runtime)
{
    char *body = allocate_response_buffer(client_fd, C300X_LARGE_RESPONSE_SIZE);
    size_t used = 0;

    if (body == NULL) { return; }
    if (!c300x_appendf(body, C300X_LARGE_RESPONSE_SIZE, &used, "{\"ok\":true,\"events\":[")) {
        send_response_too_large(client_fd);
        free(body);
        return;
    }
    for (
        int index = 0, emitted = 0;
        index < c300x_recent_events_count(&runtime->recent_events);
        index++
    ) {
        const char *event = c300x_recent_events_at(&runtime->recent_events, index);

        if (event == NULL) {
            continue;
        }
        if (!c300x_appendf(
            body,
            C300X_LARGE_RESPONSE_SIZE,
            &used,
            "%s%s",
            emitted++ == 0 ? "" : ",",
            event
        )) {
            send_response_too_large(client_fd);
            free(body);
            return;
        }
    }
    if (!c300x_appendf(body, C300X_LARGE_RESPONSE_SIZE, &used, "]}\n")) {
        send_response_too_large(client_fd);
        free(body);
        return;
    }
    send_json(client_fd, 200, "OK", body);
    free(body);
}

static void handle_subscriptions_post(
    int client_fd,
    struct agent_runtime *runtime,
    const struct c300x_config *config,
    const struct request *request
)
{
    struct subscription subscription;
    char body[1024];
    char subscription_id_json[C300X_JSON_QUOTED_LEN(sizeof(subscription.id))];
    int matching_index = -1;
    int had_existing;

    memset(&subscription, 0, sizeof(subscription));
    if (c300x_json_string_field_checked(request->body, "callback_url", subscription.callback_url, sizeof(subscription.callback_url)) < 0
        || c300x_json_string_field_checked(request->body, "token", subscription.token, sizeof(subscription.token)) < 0
        || strpbrk(subscription.token, "\r\n") != NULL) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_subscription\"}\n");
        return;
    }
    subscription_parse_events(request->body, request->body + strlen(request->body), &subscription);
    if (subscription.callback_url[0] == '\0') {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"callback_url_required\"}\n");
        return;
    }
    char host[256], port[16], path[256];
    if (!parse_http_url(subscription.callback_url, host, sizeof(host), port, sizeof(port), path, sizeof(path))) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"unsupported_callback_url\"}\n");
        return;
    }
    if (strncmp(subscription.callback_url, "https://", 8) == 0 && !c300x_https_available()) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"https_unavailable\"}\n");
        return;
    }
    if (subscription.event_count <= 0) {
        send_json(client_fd, 400, "Bad Request", subscription.event_count < 0
            ? "{\"ok\":false,\"error\":\"too_many_events\"}\n" : "{\"ok\":false,\"error\":\"events_required\"}\n");
        return;
    }
    had_existing = runtime->subscription_count > 0;
    for (int index = 0; index < runtime->subscription_count; index++) {
        if (subscription_equals(&runtime->subscriptions[index], &subscription)) {
            matching_index = index;
            break;
        }
    }
    if (matching_index >= 0) {
        snprintf(subscription.id, sizeof(subscription.id), "%s", runtime->subscriptions[matching_index].id);
        if (runtime->subscription_count == 1) {
            c300x_json_string(runtime->subscriptions[0].id, subscription_id_json, sizeof(subscription_id_json));
            snprintf(body, sizeof(body), "{\"ok\":true,\"subscription\":{\"id\":%s}}\n", subscription_id_json);
            mark_home_assistant_callback_seen(runtime, time(NULL));
            if (subscription_matches_event(&runtime->subscriptions[0], "system.metrics_changed")) {
                system_metrics_dispatch_now(config, runtime, time(NULL));
            }
            dispatch_subscription_snapshots(config, runtime, &runtime->subscriptions[0]);
            send_json(client_fd, 200, "OK", body);
            return;
        }
    }

    if (subscription.id[0] == '\0') {
        if (had_existing && runtime->subscriptions[0].id[0] != '\0') {
            snprintf(subscription.id, sizeof(subscription.id), "%s", runtime->subscriptions[0].id);
        } else {
            snprintf(subscription.id, sizeof(subscription.id), "native-%ld-0", (long)time(NULL));
        }
    }

    runtime->callback_generation++;
    c300x_callback_queue_discard_pending(runtime->callbacks);
    runtime->subscriptions[0] = subscription;
    runtime->subscription_count = 1;
    c300x_json_string(runtime->subscriptions[0].id, subscription_id_json, sizeof(subscription_id_json));
    snprintf(body, sizeof(body), "{\"ok\":true,\"subscription\":{\"id\":%s}}\n", subscription_id_json);
    mark_home_assistant_callback_seen(runtime, time(NULL));
    if (subscription_matches_event(&runtime->subscriptions[0], "system.metrics_changed")) {
        system_metrics_dispatch_now(config, runtime, time(NULL));
    }
    dispatch_subscription_snapshots(config, runtime, &runtime->subscriptions[0]);
    send_json(client_fd, 201, "Created", body);
}

static void handle_display_bridge_status(
    int client_fd,
    const struct c300x_config *config,
    const struct agent_runtime *runtime
)
{
    char body[384];
    char callback_hash[C300X_TOKEN_FINGERPRINT_LEN];
    int configured = display_bridge_runtime_active(runtime);
    int enabled = config->display_bridge_enabled && !display_bridge_runtime_disabled(runtime);

    display_bridge_callback_fingerprint(
        configured,
        display_bridge_webhook_url(config, runtime),
        display_bridge_shared_secret(config, runtime),
        callback_hash,
        sizeof(callback_hash)
    );
    snprintf(
        body,
        sizeof(body),
        "{\"ok\":true,\"enabled\":%s,\"configured\":%s,\"display_bridge_configured\":%s,\"callback_hash\":\"%s\",\"source\":\"%s\"}\n",
        enabled ? "true" : "false",
        configured ? "true" : "false",
        configured ? "true" : "false",
        callback_hash,
        (configured || display_bridge_runtime_disabled(runtime)) ? "runtime" : "none"
    );
    send_json(client_fd, 200, "OK", body);
}

static void handle_display_bridge_post(
    int client_fd,
    struct agent_runtime *runtime,
    const struct c300x_config *config,
    const struct request *request
)
{
    int enabled = 1;
    char webhook_url[C300X_MAX_URL_LEN];
    char shared_secret[C300X_MAX_TOKEN_LEN];
    char host[256];
    char port[16];
    char path[256];
    (void)config;

    if (runtime == NULL) {
        send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"runtime_unavailable\"}\n");
        return;
    }
    (void)c300x_json_bool_field(request->body, "enabled", &enabled);
    if (!enabled) {
        c300x_memo_led_update(&runtime->memo_led, 0);
        if (!display_bridge_runtime_active(runtime) && !config->display_bridge_enabled && !runtime->display_bridge_disabled) {
            handle_display_bridge_status(client_fd, config, runtime);
            return;
        }
        runtime->display_bridge_registered = 0;
        runtime->display_bridge_disabled = 1;
        runtime->display_bridge_webhook_url[0] = '\0';
        runtime->display_bridge_shared_secret[0] = '\0';
        handle_display_bridge_status(client_fd, config, runtime);
        return;
    }

    if (c300x_json_string_field_checked(request->body, "webhook_url", webhook_url, sizeof(webhook_url)) < 0
        || c300x_json_string_field_checked(request->body, "shared_secret", shared_secret, sizeof(shared_secret)) < 0
        || strpbrk(shared_secret, "\r\n") != NULL) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_display_bridge\"}\n");
        return;
    }
    if (webhook_url[0] == '\0') {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"webhook_url_required\"}\n");
        return;
    }
    if (shared_secret[0] == '\0') {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"shared_secret_required\"}\n");
        return;
    }
    if (!parse_http_url(webhook_url, host, sizeof(host), port, sizeof(port), path, sizeof(path))) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"unsupported_webhook_url\"}\n");
        return;
    }
    if (strncmp(webhook_url, "https://", 8) == 0 && !c300x_https_available()) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"https_unavailable\"}\n");
        return;
    }
    if (
        runtime->display_bridge_registered
        && !runtime->display_bridge_disabled
        && strcmp(runtime->display_bridge_webhook_url, webhook_url) == 0
        && strcmp(runtime->display_bridge_shared_secret, shared_secret) == 0
    ) {
        handle_display_bridge_status(client_fd, config, runtime);
        return;
    }
    snprintf(runtime->display_bridge_webhook_url, sizeof(runtime->display_bridge_webhook_url), "%s", webhook_url);
    snprintf(runtime->display_bridge_shared_secret, sizeof(runtime->display_bridge_shared_secret), "%s", shared_secret);
    runtime->display_bridge_registered = 1;
    runtime->display_bridge_disabled = 0;
    handle_display_bridge_status(client_fd, config, runtime);
}

static void handle_display_bridge_event_post(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    char topic[64];
    char topic_json[C300X_JSON_QUOTED_LEN(sizeof(topic))];
    char body[512];

    if (runtime == NULL) {
        send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"runtime_unavailable\"}\n");
        return;
    }
    if (!display_bridge_active(config, runtime)) {
        send_json(client_fd, 404, "Not Found", "{\"ok\":false,\"error\":\"display_bridge_disabled\"}\n");
        return;
    }
    c300x_json_string_field(request->body, "topic", topic, sizeof(topic));
    if (!subscription_event_name_valid(topic)) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_topic\"}\n");
        return;
    }

    if (!c300x_memo_led_event(&runtime->memo_led, topic, request->body)) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_unread\"}\n");
        return;
    }
    mark_home_assistant_callback_seen(runtime, time(NULL));
    int listening = ui_event_notify(runtime, topic);
    c300x_json_string(topic, topic_json, sizeof(topic_json));
    snprintf(
        body,
        sizeof(body),
        "{\"ok\":true,\"revision\":%lu,\"topic\":%s,\"listening\":%s}\n",
        runtime->ui_events.revision,
        topic_json,
        listening > 0 ? "true" : "false"
    );
    send_json(client_fd, 202, "Accepted", body);
}

static void handle_ui_media_closed(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime
)
{
    (void)config;
    if (runtime != NULL) {
        /* The GUI's onCallEnded also fires during on-demand startup and when
         * HA answers a ring, so it never ends HA media: the bus, SIP and
         * stream stops publish doorbell.media.closed. */
        ui_event_notify(runtime, "media.closed");
    }
    send_json(client_fd, 200, "OK", "{\"ok\":true,\"event\":\"media.closed\"}\n");
}

static void init_audio_codec_running_state(struct agent_runtime *runtime)
{
    struct c300x_audio_codec_status status;

    if (runtime == NULL) {
        return;
    }
    if (c300x_audio_codec_read_status(&status) && status.state[0] != '\0') {
        c300x_copy_string(
            runtime->audio_codec_running_state,
            sizeof(runtime->audio_codec_running_state),
            status.state
        );
        return;
    }
    c300x_copy_string(
        runtime->audio_codec_running_state,
        sizeof(runtime->audio_codec_running_state),
        "unknown"
    );
}

/* 1 with a boolean, 0 without the field, -1 with any other value. */
static int video_resolution_field(const char *body, const char *field, int *value)
{
    const char *at;
    if (!c300x_json_find_member(body, body + strlen(body), field, &at)) return 0;
    return c300x_json_bool_field(body, field, value) ? 1 : -1;
}

static void handle_video_resolution(int fd, struct c300x_config *config, struct agent_runtime *runtime,
                                    const struct request *request)
{
    if (!maintenance_authorized(config, request)) {
        send_maintenance_unauthorized(fd);
        return;
    }
    /* Live view wherever the camera's resolution is not fixed, as the former
     * Camera resolution select; Doorbell calls where the station's High
     * stream reaches the agent. */
    int live_ok = config->video_enabled && !c300x_device_camera_resolution_fixed();
    int ring_ok = c300x_local_high_supported(config);
    if (!live_ok && !ring_ok) {
        send_json(fd, 409, "Conflict", "{\"ok\":false,\"error\":\"video_resolution_unsupported\"}\n");
        return;
    }
    if (strcmp(request->method, "POST") == 0) {
        int live = __atomic_load_n(&config->video_av_high_resolution, __ATOMIC_RELAXED);
        int ring = __atomic_load_n(&config->video_av_ring_high_resolution, __ATOMIC_RELAXED);
        int changed;
        char error[C300X_MAX_ERROR_LEN];
        int has_live = video_resolution_field(request->body, "live_high", &live);
        int has_ring = video_resolution_field(request->body, "ring_high", &ring);
        if (has_live < 0 || has_ring < 0 || (!has_live && !has_ring)) {
            send_json(fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_video_resolution\"}\n");
            return;
        }
        if (has_live && !live_ok) {
            send_json(fd, 409, "Conflict",
                      "{\"ok\":false,\"error\":\"video_resolution_unsupported\",\"field\":\"live_high\"}\n");
            return;
        }
        if (has_ring && !ring_ok) {
            send_json(fd, 409, "Conflict",
                      "{\"ok\":false,\"error\":\"video_resolution_unsupported\",\"field\":\"ring_high\"}\n");
            return;
        }
        if (!c300x_save_video_resolution(config, live, ring, error, sizeof(error), &changed)) {
            send_json(fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"config_save_failed\"}\n");
            return;
        }
        if (changed) record_agent_write(config, runtime, "config", "video_resolution");
    } else if (strcmp(request->method, "GET") != 0) {
        send_json(fd, 405, "Method Not Allowed", "{\"ok\":false,\"error\":\"method_not_allowed\"}\n");
        return;
    }
    /* Only the views this station offers. */
    char body[80];
    snprintf(body, sizeof(body), "{\"ok\":true%s%s%s%s}\n",
             live_ok ? ",\"live_high\":" : "",
             !live_ok ? "" : __atomic_load_n(&config->video_av_high_resolution, __ATOMIC_RELAXED) ? "true" : "false",
             ring_ok ? ",\"ring_high\":" : "",
             !ring_ok ? "" : __atomic_load_n(&config->video_av_ring_high_resolution, __ATOMIC_RELAXED) ? "true" : "false");
    send_json(fd, 200, "OK", body);
}

static void handle_diagnostics_get(int client_fd, const struct agent_runtime *runtime)
{
    char last_write_class[C300X_JSON_QUOTED_LEN(sizeof(runtime->last_write_class))];
    char last_write_reason[C300X_JSON_QUOTED_LEN(sizeof(runtime->last_write_reason))];
    char last_wake_reason[C300X_JSON_QUOTED_LEN(sizeof(runtime->last_wake_reason))];
    char qml_patch_last_action[C300X_JSON_QUOTED_LEN(sizeof(runtime->qml_patch_last_action))];
    char video_media_owner[C300X_JSON_QUOTED_LEN(32)];
    char video_external_owner[C300X_JSON_QUOTED_LEN(32)];
    char video_last_block_reason[C300X_JSON_QUOTED_LEN(64)];
    struct c300x_video_status video_status;
    int video_media_running;
    int open_fd_count = count_open_fds();
    long uptime_seconds = (long)((c300x_monotonic_ms() - runtime->start_monotonic_ms) / 1000);
    int flexisip_backup_available = path_exists(C300X_FLEXISIP_INIT_BACKUP);
    int flexisip_restart_marker = flexisip_restart_marker_present();
    int flexisip_backup_marker = flexisip_backup_marker_present();
    int agent_init_script_present = access(C300X_AGENT_INIT_SCRIPT, X_OK) == 0;
    int agent_init_link_ok = agent_init_link_matches();
    char body[4096];

    c300x_json_string(runtime->last_write_class, last_write_class, sizeof(last_write_class));
    c300x_json_string(runtime->last_write_reason, last_write_reason, sizeof(last_write_reason));
    c300x_json_string(runtime->last_wake_reason, last_wake_reason, sizeof(last_wake_reason));
    c300x_json_string(runtime->qml_patch_last_action, qml_patch_last_action, sizeof(qml_patch_last_action));
    c300x_video_status(runtime->video, &video_status);
    video_media_running = (
        video_status.call_active
        || video_status.bridge_media_active
        || video_status.ring_media_active
        || video_status.home_call_active
    );
    c300x_json_string(video_status.media_owner, video_media_owner, sizeof(video_media_owner));
    c300x_json_string(video_status.external_owner, video_external_owner, sizeof(video_external_owner));
    c300x_json_string(video_status.last_block_reason, video_last_block_reason, sizeof(video_last_block_reason));
    if (
        snprintf(
            body,
            sizeof(body),
            "{"
            "\"ok\":true,"
            "\"uptime_seconds\":%ld,"
            "\"agent_write_count\":%lu,"
            "\"last_write_at\":%ld,"
            "\"last_write_reason\":%s,"
            "\"last_write_class\":%s,"
            "\"qml_patch_last_action\":%s,"
            "\"loop_iterations\":%lu,"
            "\"poll_wakeups\":%lu,"
            "\"accepted_clients\":%lu,"
            "\"last_wake_reason\":%s,"
            "\"last_poll_timeout_ms\":%d,"
            "\"last_poll_count\":%d,"
            "\"open_fd_count\":%d,"
            "\"agent_init_script_present\":%s,"
            "\"agent_init_link_ok\":%s,"
            "\"patches_held\":%s,"
            "\"agent_started_after_boot_seconds\":%lld,"
            "\"subscription_count\":%d,"
            "\"recent_event_count\":%d,"
            "\"recent_event_capacity\":%d,"
            "\"display_bridge_registered\":%s,"
            "\"display_bridge_disabled\":%s,"
            "\"home_assistant_connected_this_run\":%s,"
            "\"home_assistant_last_seen_at\":%ld,"
            "\"ui_event_revision\":%lu,"
            "\"ui_event_waiters\":%d,"
            "\"ui_event_waiter_capacity\":%d,"
            "\"ui_event_waiter_overflows\":%lu,"
            "\"ringer_gui_ready\":%s,"
            "\"ringer_command_pending\":%s,"
            "\"video_running\":%s,"
            "\"video_rtsp_server_running\":%s,"
            "\"video_media_starting\":%s,"
            "\"video_call_active\":%s,"
            "\"video_clients\":%d,"
            "\"video_media_owner\":%s,"
            "\"video_external_media_active\":%s,"
            "\"video_external_owner\":%s,"
            "\"video_last_block_reason\":%s,"
            "\"video_bridge_running\":%s,"
            "\"video_bridge_media_active\":%s,"
            "\"video_bridge_stop_in_progress\":%s,"
            "\"video_bridge_open_fds\":%d,"
            "\"video_bridge_active_threads\":%d,"
            "\"ring_receiver_running\":%s,"
            "\"ring_registered\":%s,"
            "\"ring_call_active\":%s,"
            "\"ring_media_active\":%s,"
            "\"home_call_running\":%s,"
            "\"home_call_active\":%s,"
            "\"flexisip_backup_available\":%s,"
            "\"flexisip_restart_marker\":%s,"
            "\"flexisip_backup_marker\":%s,"
            "\"flexisip_reference_state\":\"%s\""
            "}\n",
            uptime_seconds,
            runtime->agent_write_count,
            (long)runtime->last_write_at,
            last_write_reason,
            last_write_class,
            qml_patch_last_action,
            runtime->loop_iterations,
            runtime->poll_wakeups,
            runtime->accepted_clients,
            last_wake_reason,
            runtime->last_poll_timeout_ms,
            runtime->last_poll_count,
            open_fd_count,
            agent_init_script_present ? "true" : "false",
            agent_init_link_ok ? "true" : "false",
            c300x_overlay_held() ? "true" : "false",
            runtime->start_monotonic_ms / 1000,
            runtime->subscription_count,
            c300x_recent_events_count(&runtime->recent_events),
            C300X_RECENT_EVENTS_CAPACITY,
            runtime->display_bridge_registered ? "true" : "false",
            runtime->display_bridge_disabled ? "true" : "false",
            runtime->home_assistant_connected_this_run ? "true" : "false",
            (long)runtime->home_assistant_last_seen_at,
            runtime->ui_events.revision,
            c300x_ui_events_waiter_count(&runtime->ui_events),
            C300X_UI_EVENT_MAX_WAITERS,
            runtime->ui_events.waiter_overflows,
            runtime->ringer_control.gui_fd >= 0 ? "true" : "false",
            runtime->ringer_control.client_fd >= 0 ? "true" : "false",
            video_media_running ? "true" : "false",
            video_status.running ? "true" : "false",
            video_status.media_starting ? "true" : "false",
            video_status.call_active ? "true" : "false",
            video_status.clients,
            video_media_owner,
            video_status.external_media_active ? "true" : "false",
            video_external_owner,
            video_last_block_reason,
            video_status.bridge_running ? "true" : "false",
            video_status.bridge_media_active ? "true" : "false",
            video_status.bridge_stop_in_progress ? "true" : "false",
            video_status.bridge_open_fds,
            video_status.bridge_active_threads,
            video_status.ring_receiver_running ? "true" : "false",
            video_status.ring_registered ? "true" : "false",
            video_status.ring_call_active ? "true" : "false",
            video_status.ring_media_active ? "true" : "false",
            video_status.home_call_running ? "true" : "false",
            video_status.home_call_active ? "true" : "false",
            flexisip_backup_available ? "true" : "false",
            flexisip_restart_marker ? "true" : "false",
            flexisip_backup_marker ? "true" : "false",
            flexisip_reference_state()
        ) >= (int)sizeof(body)
    ) {
        send_response_too_large(client_fd);
        return;
    }
    send_json(client_fd, 200, "OK", body);
}

static void handle_subscription_delete(
    int client_fd,
    struct agent_runtime *runtime,
    const char *id
)
{
    for (int index = 0; index < runtime->subscription_count; index++) {
        if (strcmp(runtime->subscriptions[index].id, id) != 0) {
            continue;
        }
        for (int move = index + 1; move < runtime->subscription_count; move++) {
            runtime->subscriptions[move - 1] = runtime->subscriptions[move];
        }
        runtime->subscription_count--;
        runtime->callback_generation++;
        c300x_callback_queue_discard_pending(runtime->callbacks);
        send_json(client_fd, 200, "OK", "{\"ok\":true}\n");
        return;
    }
    send_json(client_fd, 404, "Not Found", "{\"ok\":false}\n");
}

static int dispatch_event_internal(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const char *event_type,
    const char *data_json,
    int ttl_seconds,
    int snapshot,
    int update_video_state
)
{
    char occurred_at[40];
    char merged_json[4096];
    char event_json[8192];
    char event_type_json[C300X_JSON_QUOTED_LEN(64)];
    char call_json[1024];
    int written;
    int delivered = 1;
    int call_result;
    const char *event_data = data_json; /* as it came: it names the media that closed */

    if (
        runtime->video != NULL
        && !c300x_video_should_dispatch_event(runtime->video, event_type)
    ) {
        return 0;
    }
    call_result = c300x_call_hub_event(&runtime->calls, event_type, data_json, call_json, sizeof(call_json));
    data_json = call_result == 2 ? call_json : data_json;
    if (update_video_state && runtime->video != NULL) {
        c300x_video_note_event(runtime->video, event_type, ttl_seconds);
    }
    c300x_event_payload_build_data_json(
        config,
        runtime != NULL ? runtime->video : NULL,
        event_type,
        data_json,
        merged_json,
        sizeof(merged_json)
    );
    if (strcmp(event_type, "doorbell.media.closed") == 0) {
        c300x_call_hub_media_closed(&runtime->calls, event_data,
                                    strstr(merged_json, "\"external_media_active\":true") != NULL);
    }
    c300x_utc_now(occurred_at, sizeof(occurred_at));
    c300x_json_string(event_type, event_type_json, sizeof(event_type_json));
    written = snprintf(
        event_json,
        sizeof(event_json),
        "{\"event_id\":\"native-%s-%llu\",\"type\":%s,\"occurred_at\":\"%s\",\"ttl_seconds\":%d,\"snapshot\":%s,\"data\":%s}",
        runtime->metrics.last.instance_id,
        ++runtime->event_sequence,
        event_type_json,
        occurred_at,
        ttl_seconds,
        snapshot ? "true" : "false",
        merged_json
    );
    if (written < 0 || (size_t)written >= sizeof(event_json)) {
        return 0;
    }
    c300x_mqtt_publish_event(&runtime->mqtt, config, event_type, event_json, merged_json);
    if (!has_matching_subscription(runtime, event_type)) {
        return 0;
    }
    c300x_recent_events_record(&runtime->recent_events, event_json);
    if (!runtime_network_online(runtime, c300x_monotonic_seconds())) {
        for (int index = 0; index < runtime->subscription_count; index++) {
            struct subscription *subscription = &runtime->subscriptions[index];
            if (!subscription_matches_event(subscription, event_type)) {
                continue;
            }
            subscription->last_ok = 0;
            snprintf(subscription->last_event_type, sizeof(subscription->last_event_type), "%s", event_type);
        }
        return 0;
    }
    for (int index = 0; index < runtime->subscription_count; index++) {
        struct subscription *subscription = &runtime->subscriptions[index];
        if (!subscription_matches_event(subscription, event_type)) {
            continue;
        }
        if (!queue_callback(config, runtime, subscription, event_json, event_type)) {
            delivered = 0;
        }
        snprintf(subscription->last_event_type, sizeof(subscription->last_event_type), "%s", event_type);
    }
    if (strcmp(event_type, "system.metrics_changed") != 0) {
        if (event_requests_metrics_refresh(event_type)) {
            system_metrics_dispatch_now(config, runtime, time(NULL));
        }
    }
    return delivered;
}

int dispatch_event(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const char *event_type,
    const char *data_json,
    int ttl_seconds
)
{
    return dispatch_event_internal(config, runtime, event_type, data_json, ttl_seconds, 0, 1);
}

void dispatch_event_snapshot(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const char *event_type,
    const char *data_json,
    int ttl_seconds
)
{
    dispatch_event_internal(config, runtime, event_type, data_json, ttl_seconds, 1, 1);
}

static void dispatch_call_event(void *user_data, const char *type, const char *data_json)
{
    struct agent_runtime *runtime = user_data;
    dispatch_event(runtime->config, runtime, type, data_json, 30);
}

static void dispatch_video_event(
    void *user_data,
    const char *event_type,
    const char *data_json,
    int ttl_seconds
)
{
    struct agent_runtime *runtime = user_data;

    if (runtime == NULL || runtime->config == NULL) {
        return;
    }
    dispatch_event_internal(runtime->config, runtime, event_type, data_json, ttl_seconds, 0, 0);
}

static int has_matching_subscription(
    const struct agent_runtime *runtime,
    const char *event_type
)
{
    if (runtime == NULL) {
        return 0;
    }
    for (int index = 0; index < runtime->subscription_count; index++) {
        if (subscription_matches_event(&runtime->subscriptions[index], event_type)) {
            return 1;
        }
    }
    return 0;
}

static int system_metrics_watch_active(
    const struct c300x_config *config,
    const struct agent_runtime *runtime
)
{
    return system_metrics_monitor_active(config)
        && has_matching_subscription(runtime, "system.metrics_changed");
}

static int system_metrics_monitor_active(const struct c300x_config *config)
{
    return config->system_metrics_enabled && config->system_metrics_watch;
}

static int min_timeout_ms(int current, int candidate)
{
    if (candidate < 0) {
        return current;
    }
    if (current < 0 || candidate < current) {
        return candidate;
    }
    return current;
}

static int event_requests_metrics_refresh(const char *event_type)
{
    return strcmp(event_type, "answering_machine.messages_changed") == 0
        || strcmp(event_type, "memos.changed") == 0;
}

static int mqtt_command_is_valid(const char *command)
{
    size_t len = strlen(command);

    if (len < 4 || len >= C300X_MAX_FRAME_LEN || command[0] != '*') {
        return 0;
    }
    if (command[len - 2] != '#' || command[len - 1] != '#') {
        return 0;
    }
    for (size_t index = 0; index < len; index++) {
        if (!isdigit((unsigned char)command[index]) && command[index] != '*' && command[index] != '#') {
            return 0;
        }
    }
    return 1;
}

static int send_mqtt_command_to_device(const struct c300x_config *config, const char *command)
{
    char port_text[16];
    struct addrinfo hints;
    struct addrinfo *result = NULL;
    struct addrinfo *item;
    int fd = -1;
    int ok = 0;

    if (!mqtt_command_is_valid(command)) {
        return 0;
    }
    snprintf(port_text, sizeof(port_text), "%u", config->mqtt_command_port);
    memset(&hints, 0, sizeof(hints));
    hints.ai_family = AF_UNSPEC;
    hints.ai_socktype = SOCK_STREAM;
    if (getaddrinfo(config->mqtt_command_host, port_text, &hints, &result) != 0) {
        return 0;
    }
    for (item = result; item != NULL; item = item->ai_next) {
        fd = socket(item->ai_family, item->ai_socktype, item->ai_protocol);
        if (fd < 0) {
            continue;
        }
        set_socket_timeout(fd, config->openwebnet_timeout_ms);
        if (connect(fd, item->ai_addr, item->ai_addrlen) == 0) {
            ok = send_all_bytes(fd, command, strlen(command)) && send_all_bytes(fd, "\n", 1);
            close(fd);
            break;
        }
        close(fd);
        fd = -1;
    }
    freeaddrinfo(result);
    return ok;
}

static void handle_mqtt_commands(const struct c300x_config *config, struct agent_runtime *runtime)
{
    char command[C300X_MAX_FRAME_LEN];

    while (c300x_mqtt_take_command(&runtime->mqtt, command, sizeof(command))) {
        if (!send_mqtt_command_to_device(config, command)) {
            fprintf(stderr, "mqtt: rejected or failed command\n");
        }
    }
}

static int local_network_online(void)
{
    struct ifaddrs *ifaddr = NULL;
    int online = 0;

    if (getifaddrs(&ifaddr) != 0) {
        return 0;
    }
    for (struct ifaddrs *item = ifaddr; item != NULL; item = item->ifa_next) {
        struct sockaddr_in *addr;
        uint32_t ipv4;
        if (
            item->ifa_addr == NULL
            || item->ifa_addr->sa_family != AF_INET
            || (item->ifa_flags & IFF_UP) == 0
            || (item->ifa_flags & IFF_LOOPBACK) != 0
#ifdef IFF_RUNNING
            || (item->ifa_flags & IFF_RUNNING) == 0
#endif
        ) {
            continue;
        }
        addr = (struct sockaddr_in *)item->ifa_addr;
        ipv4 = ntohl(addr->sin_addr.s_addr);
        if (ipv4 == 0 || (ipv4 & 0xff000000U) == 0x7f000000U || (ipv4 & 0xffff0000U) == 0xa9fe0000U) {
            continue;
        }
        online = 1;
        break;
    }
    freeifaddrs(ifaddr);
    return online;
}

static int runtime_network_online(struct agent_runtime *runtime, time_t now)
{
    int recheck_seconds;

    if (runtime == NULL) {
        return local_network_online();
    }
    recheck_seconds = runtime->network_online
        ? C300X_NETWORK_ONLINE_RECHECK_SECONDS
        : C300X_NETWORK_OFFLINE_RECHECK_SECONDS;
    if (runtime->network_checked_at > 0 && now - runtime->network_checked_at < recheck_seconds) {
        return runtime->network_online;
    }
    runtime->network_online = local_network_online();
    runtime->network_checked_at = now;
    return runtime->network_online;
}

static void system_metrics_dispatch_now(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    time_t now
)
{
    char metrics_json[2048];
    char data[2300];

    (void)now;

    if (!system_metrics_watch_active(config, runtime) || !runtime->metrics.initialized) {
        return;
    }
    if (!c300x_system_metrics_json(&runtime->metrics.last, 0, metrics_json, sizeof(metrics_json))) {
        return;
    }
    if (snprintf(data, sizeof(data), "{\"system_metrics\":%s}", metrics_json) >= (int)sizeof(data)) {
        return;
    }
    runtime->metrics.delivery_pending = 1;
    dispatch_event(config, runtime, "system.metrics_changed", data, 30);
}

static void system_metrics_dispatch_if_due(
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    time_t now
)
{
    if (c300x_system_metrics_monitor_tick(config, &runtime->metrics, runtime->video, now)) {
        system_metrics_dispatch_now(config, runtime, now);
    }
}

static int parse_openwebnet_address_event(
    const char *msg,
    const char *prefix,
    char *address,
    size_t address_len
)
{
    size_t prefix_len = strlen(prefix);
    size_t msg_len = strlen(msg);
    size_t value_len;

    if (
        msg_len <= prefix_len + 2
        || strncmp(msg, prefix, prefix_len) != 0
        || strcmp(msg + msg_len - 2, "##") != 0
    ) {
        return 0;
    }
    value_len = msg_len - prefix_len - 2;
    if (value_len == 0 || value_len >= address_len) {
        return 0;
    }
    memcpy(address, msg + prefix_len, value_len);
    address[value_len] = '\0';
    return address_is_valid(address);
}

/* prefix "*8*<what>#<kind>#", then mode 4 (audio and video) or 2 (a unit
 * without a camera, unit_media.h), then sep. Kinds 1 and 5 only: 6 is the
 * display's own channel and 15 the app's call. */
static int media_mode_frame(const char *msg, const char *prefix, char sep)
{
    size_t length = strlen(prefix);
    return strncmp(msg, prefix, length) == 0 && (msg[length] == '4' || msg[length] == '2') && msg[length + 1] == sep;
}

static int parse_openwebnet_doorbell_press_event(const char *msg)
{
    const char *prefix = "*8*1#1#";
    const char *ptr;

    if (msg == NULL || strncmp(msg, prefix, strlen(prefix)) != 0) {
        return 0;
    }
    ptr = msg + strlen(prefix);
    if (!isdigit((unsigned char)*ptr)) {
        return 0;
    }
    while (isdigit((unsigned char)*ptr)) {
        ptr++;
    }
    if (*ptr != '#') {
        return 0;
    }
    ptr++;
    if (!isdigit((unsigned char)*ptr)) {
        return 0;
    }
    while (1) {
        while (isdigit((unsigned char)*ptr)) {
            ptr++;
        }
        if (*ptr == '*') {
            ptr++;
            break;
        }
        if (*ptr != '#') {
            return 0;
        }
        ptr++;
        if (!isdigit((unsigned char)*ptr)) {
            return 0;
        }
    }
    if (!isdigit((unsigned char)*ptr)) {
        return 0;
    }
    while (isdigit((unsigned char)*ptr)) {
        ptr++;
    }
    return strcmp(ptr, "##") == 0;
}

static void dispatch_setting_state(struct agent_runtime *runtime, const char *type,
                                   const char *data, enum c300x_setting_transition transition)
{
    if (runtime == NULL || runtime->config == NULL) return;
    if (transition == C300X_SETTING_CHANGED)
        dispatch_event(runtime->config, runtime, type, data, 0);
    else if (transition != C300X_SETTING_SAME)
        dispatch_event_snapshot(runtime->config, runtime, type, data, 0);
}

static void remember_smartphone_forwarding_mode(struct agent_runtime *runtime, int code, const char *raw)
{
    if (runtime == NULL) return;
    const char *mode = c300x_smartphone_mode_from_code(code);
    char body[C300X_JSON_QUOTED_LEN(C300X_MAX_FRAME_LEN) + 160], quoted[48], raw_json[C300X_JSON_QUOTED_LEN(C300X_MAX_FRAME_LEN)];
    enum c300x_setting_transition transition = c300x_setting_observe(&runtime->forwarding_state, mode != NULL, code);
    if (mode && transition != C300X_SETTING_SAME) runtime->ring_forwarding_refresh = 1;
    snprintf(body, sizeof(body), "{\"available\":%s,\"mode\":%s,\"raw\":%s}", mode ? "true" : "false",
             c300x_json_string_or_null(mode, quoted, sizeof(quoted)),
             c300x_json_string_or_null(raw, raw_json, sizeof(raw_json)));
    dispatch_setting_state(runtime, "smartphone_forwarding.changed", body, transition);
}

static void remember_ringer_muted(struct agent_runtime *runtime, int muted, const char *raw, const char *source)
{
    if (runtime == NULL) return;
    int available = muted == 0 || muted == 1;
    char body[C300X_JSON_QUOTED_LEN(C300X_MAX_FRAME_LEN) + 160], raw_json[C300X_JSON_QUOTED_LEN(C300X_MAX_FRAME_LEN)], source_json[48];
    enum c300x_setting_transition transition = c300x_setting_observe(&runtime->ringer_muted_state, available, muted);
    snprintf(body, sizeof(body), "{\"available\":%s,\"muted\":%s,\"raw\":%s,\"source\":%s}", available ? "true" : "false",
             available ? (muted ? "true" : "false") : "null",
             c300x_json_string_or_null(raw, raw_json, sizeof(raw_json)),
             c300x_json_string_or_null(source, source_json, sizeof(source_json)));
    dispatch_setting_state(runtime, runtime->ringer_muted_state.last_valid ? "ringer.muted" : "ringer.unmuted", body, transition);
}

static int ringer_mute_is_ring_answer_transition(struct agent_runtime *runtime, int muted)
{
    struct c300x_video_status status;

    if (!muted || runtime == NULL || runtime->video == NULL) {
        return 0;
    }
    c300x_video_status(runtime->video, &status);
    return status.ring_audio_active || status.ring_answer_requested || status.ring_answered;
}

static void remember_ringer_volume(struct agent_runtime *runtime, int volume, const char *raw)
{
    if (runtime == NULL) return;
    int available = volume >= C300X_RINGER_VOLUME_MIN && volume <= C300X_RINGER_VOLUME_MAX;
    char body[C300X_JSON_QUOTED_LEN(C300X_MAX_FRAME_LEN) + 160], value[16], raw_json[C300X_JSON_QUOTED_LEN(C300X_MAX_FRAME_LEN)];
    enum c300x_setting_transition transition = c300x_setting_observe(&runtime->ringer_volume_state, available, volume);
    snprintf(value, sizeof(value), "%d", volume);
    snprintf(body, sizeof(body), "{\"available\":%s,\"volume\":%s,\"raw\":%s}", available ? "true" : "false", available ? value : "null",
             c300x_json_string_or_null(raw, raw_json, sizeof(raw_json)));
    dispatch_setting_state(runtime, "ringer.volume_changed", body, transition);
}

static void remember_ringer_status(struct agent_runtime *runtime, const char *body, int muted, int volume)
{
    char muted_raw[C300X_MAX_FRAME_LEN], volume_raw[C300X_MAX_FRAME_LEN];
    c300x_json_string_field(body, "raw", muted_raw, sizeof(muted_raw));
    c300x_json_string_field(body, "volume_raw", volume_raw, sizeof(volume_raw));
    remember_ringer_muted(runtime, muted, muted_raw[0] ? muted_raw : NULL, NULL);
    remember_ringer_volume(runtime, volume, volume_raw[0] ? volume_raw : NULL);
}

static void sync_ring_receiver_for_forwarding(struct agent_runtime *runtime);

static void refresh_smartphone_forwarding_mode(
    const struct c300x_config *config,
    struct agent_runtime *runtime
)
{
    char reply[C300X_MAX_FRAME_LEN];
    char error[C300X_MAX_ERROR_LEN];
    int code;

    if (config == NULL || runtime == NULL) {
        return;
    }
    if (!c300x_openwebnet_send(config, "*#8**37##", reply, sizeof(reply), error, sizeof(error))) {
        remember_smartphone_forwarding_mode(runtime, -1, NULL);
        return;
    }
    if (c300x_smartphone_code_from_reply(reply, &code)) {
        runtime->ring_forwarding_refresh = 1;
        remember_smartphone_forwarding_mode(runtime, code, reply);
        sync_ring_receiver_for_forwarding(runtime);
    } else remember_smartphone_forwarding_mode(runtime, -1, reply);
}

static int smartphone_forwarding_allows_ring_receiver(const struct agent_runtime *runtime)
{
    return runtime != NULL
        && runtime->forwarding_state.known
        && (runtime->forwarding_state.last_valid == 1
            || (runtime->forwarding_state.last_valid == 0 && c300x_device_user_smartphone_ring_ha() == 1));
}

static void sync_ring_receiver_for_forwarding(struct agent_runtime *runtime)
{
    if (runtime == NULL || runtime->video == NULL || !runtime->forwarding_state.known) {
        return;
    }
    /* A route write can finish without a mode event. Only the revision is sampled
     * on an idle loop; resolving the actual route is reserved for a refresh. */
    unsigned revision = c300x_device_user_route_revision();
    int route_changed = revision != runtime->ring_route_revision;
    runtime->ring_route_revision = revision;
    if (!runtime->ring_forwarding_refresh && !(route_changed && runtime->forwarding_state.last_valid == 0)) return;
    runtime->ring_forwarding_refresh = 0;
    c300x_video_control_settle(&runtime->video_control);
    c300x_video_set_ring_receiver_enabled(
        runtime->video,
        smartphone_forwarding_allows_ring_receiver(runtime)
    );
}

static int action_payload(char *data, size_t length, const char *raw, const char *address, const char *origin)
{
    size_t used = 0;
    if (!origin) return c300x_appendf(data, length, &used, "{\"raw\":%s,\"address\":%s}", raw, address);
    return c300x_appendf(data, length, &used, "{\"raw\":%s,\"address\":%s,\"source\":\"%s\"}", raw, address, origin);
}

static int map_openwebnet_event(
    struct agent_runtime *runtime,
    const char *msg,
    const char *origin,
    char *type,
    size_t type_len,
    char *data,
    size_t data_len
)
{
    int code;
    char address[C300X_MAX_ADDRESS_LEN];
    char raw_json[C300X_JSON_QUOTED_LEN(C300X_MAX_FRAME_LEN)];
    char address_json[C300X_JSON_QUOTED_LEN(C300X_MAX_ADDRESS_LEN)];

    if (strlen(msg) >= C300X_MAX_FRAME_LEN) {
        return 0;
    }
    c300x_json_string(msg, raw_json, sizeof(raw_json));

    if (c300x_ringer_volume_from_reply(msg, &code)) {
        remember_ringer_volume(runtime, code, msg);
        return 0;
    }
    if (sscanf(msg, "*#8**33*%d##", &code) == 1 || sscanf(msg, "*#8**#33*%d##", &code) == 1) {
        int muted;
        if (code != 0 && code != 1) {
            return 0;
        }
        muted = code == 0;
        if (ringer_mute_is_ring_answer_transition(runtime, muted)) {
            return 0;
        }
        remember_ringer_muted(runtime, muted, msg, NULL);
        return 0;
    }
    if (c300x_smartphone_code_from_reply(msg, &code)) {
        remember_smartphone_forwarding_mode(runtime, code, msg);
        sync_ring_receiver_for_forwarding(runtime);
        return 0;
    }
    if (parse_openwebnet_address_event(msg, "*8*19*", address, sizeof(address))) {
        if (c300x_local_action_event_is_duplicate(
            runtime != NULL ? &runtime->local_action_events : NULL,
            "door_unlock.started",
            address,
            c300x_monotonic_ms()
        )) {
            return 0;
        }
        c300x_json_string(address, address_json, sizeof(address_json));
        c300x_copy_string(type, type_len, "door_unlock.started");
        return action_payload(data, data_len, raw_json, address_json, origin);
    }
    if (parse_openwebnet_address_event(msg, "*8*20*", address, sizeof(address))) {
        if (c300x_local_action_event_is_duplicate(
            runtime != NULL ? &runtime->local_action_events : NULL,
            "door_unlock.ended",
            address,
            c300x_monotonic_ms()
        )) {
            return 0;
        }
        c300x_json_string(address, address_json, sizeof(address_json));
        c300x_copy_string(type, type_len, "door_unlock.ended");
        return action_payload(data, data_len, raw_json, address_json, origin);
    }
    if (parse_openwebnet_address_event(msg, "*8*21*", address, sizeof(address))) {
        const char *event_type = "stair_light.activated";
        if (c300x_local_action_event_is_duplicate(
            runtime != NULL ? &runtime->local_action_events : NULL,
            "stair_light.activated",
            address,
            c300x_monotonic_ms()
        )) {
            event_type = "stair_light.retriggered";
            if (!has_matching_subscription(runtime, event_type)) {
                return 0;
            }
        }
        c300x_json_string(address, address_json, sizeof(address_json));
        c300x_copy_string(type, type_len, event_type);
        return action_payload(data, data_len, raw_json, address_json, origin);
    }
    if (parse_openwebnet_address_event(msg, "*8*22*", address, sizeof(address))) {
        if (c300x_local_action_event_is_duplicate(
            runtime != NULL ? &runtime->local_action_events : NULL,
            "stair_light.released",
            address,
            c300x_monotonic_ms()
        )) {
            return 0;
        }
        c300x_json_string(address, address_json, sizeof(address_json));
        c300x_copy_string(type, type_len, "stair_light.released");
        return action_payload(data, data_len, raw_json, address_json, origin);
    }
    if (media_mode_frame(msg, "*8*1#5#", '#')) {
        size_t used = 0;
        c300x_copy_string(type, type_len, "doorbell.view_requested");
        return c300x_appendf(data, data_len, &used, "{\"raw\":%s}", raw_json);
    }
    if (media_mode_frame(msg, "*8*2#1#", '*')) {
        size_t used = 0;
        c300x_copy_string(type, type_len, "doorbell.view_requested");
        return c300x_appendf(data, data_len, &used, "{\"raw\":%s}", raw_json);
    }
    if (media_mode_frame(msg, "*8*3#1#", '*') || media_mode_frame(msg, "*8*3#5#", '*') || strcmp(msg, "*7*0*##") == 0) {
        size_t used = 0;
        c300x_copy_string(type, type_len, "doorbell.media.closed");
        return c300x_appendf(data, data_len, &used, "{\"raw\":%s}", raw_json);
    }
    if (parse_openwebnet_doorbell_press_event(msg)) {
        size_t used = 0;
        c300x_copy_string(type, type_len, "doorbell.pressed");
        return c300x_appendf(data, data_len, &used, "{\"raw\":%s}", raw_json);
    }
    return 0;
}

static int doorbell_media_closed_is_answer_transition(struct agent_runtime *runtime)
{
    struct c300x_video_status status;

    if (runtime == NULL || runtime->video == NULL) {
        return 0;
    }
    c300x_video_status(runtime->video, &status);
    return (
        status.ring_audio_active
        || status.ring_answer_requested
        || status.ring_answered
    );
}

static int doorbell_media_closed_is_ondemand_start_transition(
    struct agent_runtime *runtime,
    const char *msg
)
{
    if (
        runtime == NULL
        || runtime->video == NULL
        || msg == NULL
        || (!media_mode_frame(msg, "*8*3#1#", '*') && !media_mode_frame(msg, "*8*3#5#", '*'))
    ) {
        return 0;
    }
    return c300x_video_ignore_transient_media_closed(runtime->video);
}

static int doorbell_view_requested_is_ondemand_start_transition(
    struct agent_runtime *runtime,
    const char *msg
)
{
    if (
        runtime == NULL
        || runtime->video == NULL
        || msg == NULL
        || (!media_mode_frame(msg, "*8*1#5#", '#') && !media_mode_frame(msg, "*8*2#1#", '*'))
    ) {
        return 0;
    }
    return c300x_video_ignore_transient_view_requested(runtime->video);
}

static void handle_udp_event(
    int udp_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime
)
{
    unsigned char buffer[2048];
    struct sockaddr_in source;
    socklen_t source_len = sizeof(source);
    ssize_t received = recvfrom(udp_fd, buffer, sizeof(buffer), 0, (struct sockaddr *)&source, &source_len);
    int system_end;
    int msg_start;
    int msg_end;
    char system[64];
    char msg[512];
    char type[64];
    char data[768];

    if (received <= 0) {
        return;
    }
    /* Only the device's own services send these frames; a frame from another
     * host on the network would inject events. */
    if (source_len < sizeof(source) || !c300x_udp_source_is_local(&source)) {
        return;
    }
    system_end = -1;
    for (int index = 8; index < received; index++) {
        if (buffer[index] == 0) {
            system_end = index;
            break;
        }
    }
    if (system_end < 0 || system_end - 8 >= (int)sizeof(system)) {
        return;
    }
    memcpy(system, buffer + 8, (size_t)(system_end - 8));
    system[system_end - 8] = '\0';
    /* Command evidence alone never fires a door or light event. */
    int gui = strcmp(system, "aswm") == 0;
    if (!gui && strcmp(system, "OPEN") != 0) {
        return;
    }
    msg_start = system_end + 13;
    if (msg_start >= received) {
        return;
    }
    msg_end = (int)received;
    for (int index = msg_start; index < received; index++) {
        if (buffer[index] == 0) {
            msg_end = index;
            break;
        }
    }
    if (msg_end <= msg_start || msg_end - msg_start >= (int)sizeof(msg)) {
        return;
    }
    memcpy(msg, buffer + msg_start, (size_t)(msg_end - msg_start));
    msg[msg_end - msg_start] = '\0';
    const char *origin = c300x_action_origin(&runtime->local_action_events, gui, buffer,
                                             (size_t)received, msg, c300x_monotonic_ms());
    if (gui) {
        c300x_pickup_note(&runtime->calls.calls, runtime->calls.own_where, buffer, (size_t)received, msg,
                          runtime->forwarding_state.known && runtime->forwarding_state.last_valid == 0,
                          c300x_monotonic_ms());
        c300x_call_hub_gui_frame(&runtime->calls, msg);
        return;
    }
    c300x_announce_door_frame(&runtime->announce, msg);
    c300x_mic_capture_door_frame(&runtime->mic, msg);
    c300x_livecam_door_frame(&runtime->livecam, msg);
    c300x_call_hub_frame(&runtime->calls, msg);
    int confirmed_muted;
    if (c300x_ringer_muted_from_reply(msg, &confirmed_muted)) {
        /* A multicast write echo is intent, not completed hardware state. */
        if (strncmp(msg, "*#8**#33*", sizeof("*#8**#33*") - 1) == 0) {
            if (runtime->ringer_control.client_fd >= 0) {
                return;
            }
        } else if (c300x_ringer_control_confirm(
                       &runtime->ringer_control, confirmed_muted)) {
            return;
        } else {
            c300x_ringer_control_observe(&runtime->ringer_control, confirmed_muted,
                c100x_activation_confirmed(&runtime->c100x_activation));
        }
    }
    if (map_openwebnet_event(runtime, msg, origin, type, sizeof(type), data, sizeof(data))) {
        if (strcmp(type, "doorbell.media.closed") == 0 && runtime != NULL) {
            c300x_video_note_bus_call_end(runtime->video);
        }
        if (
            strcmp(type, "doorbell.view_requested") == 0
            && doorbell_view_requested_is_ondemand_start_transition(runtime, msg)
        ) {
            return;
        }
        if (
            strcmp(type, "doorbell.media.closed") == 0
            && (
                doorbell_media_closed_is_answer_transition(runtime)
                || doorbell_media_closed_is_ondemand_start_transition(runtime, msg)
            )
        ) {
            return;
        }
        if (
            strcmp(type, "doorbell.media.closed") == 0
            && runtime != NULL
            && runtime->video != NULL
            && !c300x_video_consume_media_closed_event(runtime->video)
        ) {
            return;
        }
        dispatch_event(config, runtime, type, data, 30);
    }
}

static int join_udp_event_multicast_group(int fd, const struct c300x_config *config)
{
    struct ip_mreq membership;
    struct in_addr group_address;

    memset(&membership, 0, sizeof(membership));
    if (inet_pton(AF_INET, config->events_group, &group_address) != 1) {
        fprintf(stderr, "warning: invalid UDP event multicast group; continuing with bound UDP socket\n");
        return 0;
    }
    membership.imr_multiaddr = group_address;
    membership.imr_interface.s_addr = htonl(INADDR_ANY);
    if (setsockopt(fd, IPPROTO_IP, IP_ADD_MEMBERSHIP, &membership, sizeof(membership)) != 0) {
        fprintf(stderr, "warning: failed to join UDP event multicast group; continuing with bound UDP socket: %s\n", strerror(errno));
        return 0;
    }
    return 1;
}

static int create_udp_event_socket(const struct c300x_config *config, int *joined)
{
    int fd;
    struct sockaddr_in address;

    if (!config->events_enabled) {
        return -1;
    }
    fd = socket(AF_INET, SOCK_DGRAM, 0);
    if (fd < 0) {
        return -1;
    }
    set_fd_cloexec(fd);
    /* poll() can report a datagram the kernel then drops (bad checksum): a
     * blocking recvfrom() would hold the whole loop until the next one. */
    set_fd_nonblocking(fd);
    allow_socket_reuse(fd);
    memset(&address, 0, sizeof(address));
    address.sin_family = AF_INET;
    address.sin_addr.s_addr = htonl(INADDR_ANY);
    address.sin_port = htons(config->events_port);
    if (bind(fd, (struct sockaddr *)&address, sizeof(address)) != 0) {
        close(fd);
        return -1;
    }
    *joined = join_udp_event_multicast_group(fd, config);
    return fd;
}

static int make_listener(const char *host, uint16_t port)
{
    int fd;
    int is_ipv6 = strchr(host, ':') != NULL;
    int opt = 0;

    fd = socket(is_ipv6 ? AF_INET6 : AF_INET, SOCK_STREAM, 0);
    if (fd < 0) {
        return -1;
    }
    set_fd_cloexec(fd);
    allow_socket_reuse(fd);
    if (is_ipv6) {
        struct sockaddr_in6 address6;
        memset(&address6, 0, sizeof(address6));
        address6.sin6_family = AF_INET6;
        address6.sin6_port = htons(port);
        if (inet_pton(AF_INET6, host, &address6.sin6_addr) != 1) {
            close(fd);
            return -1;
        }
        (void)setsockopt(fd, IPPROTO_IPV6, IPV6_V6ONLY, &opt, sizeof(opt));
        if (bind(fd, (struct sockaddr *)&address6, sizeof(address6)) != 0) {
            close(fd);
            return -1;
        }
    } else {
        struct sockaddr_in address;
        memset(&address, 0, sizeof(address));
        address.sin_family = AF_INET;
        address.sin_port = htons(port);
        if (inet_pton(AF_INET, host, &address.sin_addr) != 1) {
            close(fd);
            return -1;
        }
        if (bind(fd, (struct sockaddr *)&address, sizeof(address)) != 0) {
            close(fd);
            return -1;
        }
    }
    if (listen(fd, 8) != 0) {
        close(fd);
        return -1;
    }
    set_fd_nonblocking(fd);
    return fd;
}

void send_json(int client_fd, int status, const char *reason, const char *body)
{
    if (c300x_openwebnet_deferred()) {
        /* The request runs again with the result; it is answered then. */
        return;
    }
    c300x_http_send_json(client_fd, status, reason, body);
}

static void send_auth_required(int client_fd)
{
    send_response(
        client_fd,
        401,
        "Unauthorized",
        "{\"ok\":false,\"error\":\"unauthorized\"}\n",
        "WWW-Authenticate: Bearer\r\n"
    );
}

static void emit_activation_event(void *context, const char *type, const char *data)
{
    struct agent_runtime *runtime = context;
    dispatch_event(runtime->config, runtime, type, data, 0);
}

static void emit_display_event(void *context, const char *type, const char *data)
{
    dispatch_event_internal(((struct agent_runtime *)context)->config, context, type, data, 30, 0, 0);
}
static struct c300x_activation_routes activation_routes(const struct c300x_config *config,
                                                        struct agent_runtime *runtime)
{
    struct c300x_activation_routes routes = {config, &runtime->activation_discovery, &runtime->calls,
                                             &runtime->local_action_events, emit_activation_event, runtime};
    return routes;
}

static void api_capabilities(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime
)
{
    char *body = allocate_response_buffer(client_fd, C300X_LARGE_RESPONSE_SIZE);
    char firmware_value[C300X_MAX_VERSION_LEN];
    char bundle_hash[C300X_AGENT_BUNDLE_HASH_LEN];
    char bundle_agent_version[C300X_MAX_VERSION_LEN];
    char bundle_api_version[16];
    char c100x[768 + 96] = "";
    struct c300x_video_status video_status = {0};

    if (body == NULL) {
        return;
    }
    (void)read_agent_bundle_metadata(
        config, bundle_hash, sizeof(bundle_hash),
        bundle_agent_version, sizeof(bundle_agent_version),
        bundle_api_version, sizeof(bundle_api_version)
    );
    resolve_device_firmware(firmware_value, sizeof(firmware_value));
    if (runtime != NULL && runtime->video != NULL) {
        c300x_video_status(runtime->video, &video_status);
    }
    enum picture_route picture = runtime ? picture_worker_request(&runtime->video_control,
        runtime->video, &video_status, NULL, NULL) : PICTURE_UNAVAILABLE;
    if (picture == PICTURE_DEFERRED) { free(body); return; }
    if (runtime != NULL) {
        c100x_display_capability(&runtime->c100x_activation, c100x, 768);
        c300x_http_livecam_capability(&runtime->livecam, c100x + strlen(c100x), sizeof(c100x) - strlen(c100x));
    }
    struct c300x_activation_routes activations = runtime != NULL ? activation_routes(config, runtime)
                                                                 : (struct c300x_activation_routes){0};
    int activations_count = runtime != NULL ? c300x_activations_count(&activations) : 0;
    const struct c300x_device_profile profile = c300x_device_profile();
    char board[C300X_DEVICE_BOARD_LEN], article[C300X_DEVICE_ARTICLE_LEN];
    char stair_light[C300X_MAX_ADDRESS_LEN];
    (void)c300x_stair_light_address(config, stair_light, sizeof(stair_light));
    c300x_device_board(board, sizeof(board));
    c300x_device_article(article, sizeof(article));
    const struct c300x_capabilities_context context = {
        .device_id = config->station_id,
        .device_model = c300x_device_model_name(profile.model),
        .display_kind = c300x_display_kind_name(profile.display),
        .model_check = c300x_device_model_check_name(profile.model_check),
        .board = board,
        .article = article,
        .memo_led_present = runtime != NULL && runtime->memo_led.claim_dir >= 0,
        .star_key = config->maintenance_qml_patch_enabled &&
            (c300x_device_firmware_features(firmware_value) & C300X_STATION_STAR_KEY),
        .floor_bell = runtime != NULL && runtime->floor_bell.fd >= 0,
        /* Firmware 3.0.x has no IPv6 firewall start script to patch. */
        .ipv6_firewall_hook = access(config->maintenance_ipv6_firewall_path, F_OK) == 0,
        .picture_supported = picture == PICTURE_DIRECT || (runtime && c300x_gui_supports_picture(&runtime->ringer_control)),
        .device_firmware = firmware_value,
        .bundle_hash = bundle_hash,
        .stair_light_address = stair_light,
        .maintenance_supported = maintenance_auth_available(config),
        .activations_count = activations_count,
        .device_codec_pcmu = video_status.device_codec_pcmu,
        .camera_resolution_fixed = c300x_device_camera_resolution_fixed(),
        .camera_quality_dual = c300x_device_camera_has_dual_quality(),
        .video_resolution_ring = c300x_local_high_supported(config),
        .display_features = c300x_device_display_features(),
        .announcements_supported = runtime != NULL && c300x_announce_supported(&runtime->announce),
        .mic_capture = runtime != NULL ? c300x_mic_capture_offer(&runtime->mic) : 0,
        .https_callbacks = c300x_https_available(),
        .https_callbacks_enabled = c300x_https_enabled(),
        .ringer_min_volume = C300X_RINGER_VOLUME_ACTIVE_MIN,
        .ringer_max_volume = C300X_RINGER_VOLUME_MAX,
        .ringer_volume_step = C300X_RINGER_VOLUME_STEP,
        .takeover_pending = c300x_overlay_takeover_pending(),
        .c100x = c100x,
    };
    if (!c300x_capabilities_json(config, &context, body, C300X_LARGE_RESPONSE_SIZE)) {
        send_response_too_large(client_fd);
        free(body);
        return;
    }
    send_json(client_fd, 200, "OK", body);
    free(body);
}

static void api_state(
    int client_fd,
    const struct c300x_config *config,
    const struct agent_runtime *runtime
)
{
    char body[2048];
    char video_path_escaped[C300X_MAX_PATH_JSON_LEN];
    char smartphone_forwarding_json[32];
    char ringer_muted_json[8];
    char ringer_volume_json[16];
    struct c300x_video_status video_status;
    int video_available = 0;
    const char *smartphone_forwarding = NULL;
    const char *video_path = NULL;

    if (runtime != NULL && runtime->video != NULL) {
        c300x_video_status(runtime->video, &video_status);
        video_available = video_status.enabled;
    }
    if (runtime != NULL && runtime->forwarding_state.known) {
        smartphone_forwarding = c300x_smartphone_mode_from_code((int)runtime->forwarding_state.last_valid);
    }
    if (config->video_enabled) {
        video_path = config->video_rtsp_video_path;
    }
    if (smartphone_forwarding != NULL) {
        snprintf(smartphone_forwarding_json, sizeof(smartphone_forwarding_json), "\"%s\"", smartphone_forwarding);
    } else {
        snprintf(smartphone_forwarding_json, sizeof(smartphone_forwarding_json), "null");
    }
    if (runtime != NULL && runtime->ringer_muted_state.known) {
        snprintf(ringer_muted_json, sizeof(ringer_muted_json), "%s", runtime->ringer_muted_state.last_valid ? "true" : "false");
    } else {
        snprintf(ringer_muted_json, sizeof(ringer_muted_json), "null");
    }
    if (runtime != NULL && runtime->ringer_volume_state.known) {
        snprintf(ringer_volume_json, sizeof(ringer_volume_json), "%d", (int)runtime->ringer_volume_state.last_valid);
    } else {
        snprintf(ringer_volume_json, sizeof(ringer_volume_json), "null");
    }

    if (video_path != NULL) {
        c300x_json_escape_string(video_path, video_path_escaped, sizeof(video_path_escaped));
        snprintf(
            body,
            sizeof(body),
            "{"
            "\"state\":{"
            "\"doorbell\":\"idle\","
            "\"video_available\":%s,"
            "\"video_stream_path\":\"%s\","
            "\"smartphone_forwarding\":%s,"
            "\"ringer_muted\":%s,"
            "\"ringer_volume\":%s,"
            "\"answering_machine_enabled\":null"
            "}"
            "}\n",
            video_available ? "true" : "false",
            video_path_escaped,
            smartphone_forwarding_json,
            ringer_muted_json,
            ringer_volume_json
        );
    } else {
        snprintf(
            body,
            sizeof(body),
            "{"
            "\"state\":{"
            "\"doorbell\":\"idle\","
            "\"video_available\":false,"
            "\"video_stream_path\":null,"
            "\"smartphone_forwarding\":%s,"
            "\"ringer_muted\":%s,"
            "\"ringer_volume\":%s,"
            "\"answering_machine_enabled\":null"
            "}"
            "}\n",
            smartphone_forwarding_json,
            ringer_muted_json,
            ringer_volume_json
        );
    }
    send_json(client_fd, 200, "OK", body);
}

static void handle_system_metrics(int client_fd, const struct agent_runtime *runtime)
{
    char body[4096];

    if (runtime == NULL || !runtime->metrics.initialized) {
        send_json(client_fd, 503, "Service Unavailable", "{\"ok\":false,\"error\":\"system_metrics_inactive\"}\n");
        return;
    }
    if (!c300x_system_metrics_json(&runtime->metrics.last, 1, body, sizeof(body))) {
        send_response_too_large(client_fd);
        return;
    }
    strncat(body, "\n", sizeof(body) - strlen(body) - 1);
    send_json(client_fd, 200, "OK", body);
}

void send_device_error(int client_fd, const char *error)
{
    char body[2048];
    char error_json[C300X_JSON_QUOTED_LEN(C300X_MAX_ERROR_LEN)];
    c300x_json_string(error, error_json, sizeof(error_json));
    snprintf(body, sizeof(body), "{\"ok\":false,\"error\":%s}\n", error_json);
    send_json(client_fd, 502, "Bad Gateway", body);
}

static void handle_smartphone_get(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime
)
{
    char reply[C300X_MAX_FRAME_LEN];
    char error[C300X_MAX_ERROR_LEN];
    const char *mode;
    int code;
    char body[2048];
    char reply_json[C300X_JSON_QUOTED_LEN(C300X_MAX_FRAME_LEN)];

    if (!c300x_openwebnet_send(config, "*#8**37##", reply, sizeof(reply), error, sizeof(error))) {
        if (c300x_openwebnet_deferred()) return;
        remember_smartphone_forwarding_mode(runtime, -1, NULL);
        send_device_error(client_fd, error);
        return;
    }
    c300x_json_string(reply, reply_json, sizeof(reply_json));
    mode = c300x_smartphone_mode_from_reply(reply);
    if (mode == NULL) {
        remember_smartphone_forwarding_mode(runtime, -1, reply);
        snprintf(body, sizeof(body), "{\"ok\":true,\"mode\":null,\"status\":\"unknown\",\"raw\":%s}\n", reply_json);
    } else {
        if (c300x_smartphone_code_from_reply(reply, &code)) {
            runtime->ring_forwarding_refresh = 1;
            remember_smartphone_forwarding_mode(runtime, code, reply);
            sync_ring_receiver_for_forwarding(runtime);
        }
        snprintf(body, sizeof(body), "{\"ok\":true,\"mode\":\"%s\",\"raw\":%s}\n", mode, reply_json);
    }
    send_json(client_fd, 200, "OK", body);
}

static void handle_smartphone_post(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    char mode[32];
    const char *command;
    char reply[C300X_MAX_FRAME_LEN];
    char readback_reply[C300X_MAX_FRAME_LEN];
    char error[C300X_MAX_ERROR_LEN];
    const char *readback;
    const char *failure = NULL;
    char body[2 * C300X_JSON_QUOTED_LEN(C300X_MAX_FRAME_LEN) + 512];
    char reply_json[C300X_JSON_QUOTED_LEN(C300X_MAX_FRAME_LEN)];
    char readback_json[C300X_JSON_QUOTED_LEN(C300X_MAX_FRAME_LEN)];
    char mode_json[32];
    char failure_json[64];
    int status = 200;
    int enabled;

    c300x_json_string_field(request->body, "mode", mode, sizeof(mode));
    if (mode[0] == '\0' && c300x_json_bool_field(request->body, "enabled", &enabled)) {
        snprintf(mode, sizeof(mode), "%s", enabled ? "enabled" : "blocked");
    }
    command = c300x_smartphone_command_from_mode(mode);
    if (command == NULL) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_smartphone_forwarding_mode\"}\n");
        return;
    }
    if (!runtime->forwarding_state.known) {
        int baseline;
        if (!c300x_openwebnet_send(config, "*#8**37##", readback_reply, sizeof(readback_reply), error, sizeof(error))) {
            send_device_error(client_fd, error);
            return;
        }
        if (!c300x_smartphone_code_from_reply(readback_reply, &baseline)) {
            send_json(client_fd, 503, "Unavailable", "{\"ok\":false,\"error\":\"smartphone_forwarding_baseline_unavailable\"}\n");
            return;
        }
        remember_smartphone_forwarding_mode(runtime, baseline, readback_reply);
        sync_ring_receiver_for_forwarding(runtime);
    }
    if (!c300x_openwebnet_write_readback(
        config, command, 0, "*#8**37##",
        reply, sizeof(reply),
        readback_reply, sizeof(readback_reply),
        error, sizeof(error)
    )) {
        if (c300x_openwebnet_deferred()) return;
        remember_smartphone_forwarding_mode(runtime, -1, NULL);
        send_device_error(client_fd, error);
        return;
    }
    readback = c300x_smartphone_mode_from_reply(readback_reply);
    if (readback != NULL) {
        char type[64];
        char data[768];

        runtime->ring_forwarding_refresh = 1;
        if (map_openwebnet_event(runtime, readback_reply, NULL, type, sizeof(type), data, sizeof(data))) {
            dispatch_event(config, runtime, type, data, 0);
        }
    } else remember_smartphone_forwarding_mode(runtime, -1, readback_reply);
    c300x_json_string(reply, reply_json, sizeof(reply_json));
    c300x_json_string(readback_reply, readback_json, sizeof(readback_json));
    if (
        strcmp(reply, "*#*1##") != 0
        && c300x_smartphone_mode_from_reply(reply) == NULL
    ) {
        failure = "smartphone_forwarding_write_failed";
        status = 502;
    } else if (readback == NULL) {
        failure = "smartphone_forwarding_readback_failed";
        status = 502;
    } else if (strcmp(readback, mode) != 0) {
        failure = "smartphone_forwarding_not_applied";
        status = 409;
    }
    snprintf(
        body,
        sizeof(body),
        "{\"ok\":%s,\"error\":%s,\"requested_mode\":\"%s\",\"mode\":%s,\"raw\":%s,\"mode_raw\":%s}\n",
        failure == NULL ? "true" : "false",
        c300x_json_string_or_null(failure, failure_json, sizeof(failure_json)),
        mode,
        c300x_json_string_or_null(readback, mode_json, sizeof(mode_json)),
        reply_json,
        readback_json
    );
    send_json(client_fd, status, status == 200 ? "OK" : status == 409 ? "Conflict" : "Bad Gateway", body);
}

static void touch_tone_changed(void *ctx, int changed)
{
    struct agent_runtime *runtime = ctx;
    char body[128];
    c300x_touch_tone_status(&runtime->touch_tone, body, sizeof(body));
    if (changed)
        dispatch_event(runtime->config, runtime, "display.touch_tone_changed", body, 0);
    else
        dispatch_event_snapshot(runtime->config, runtime, "display.touch_tone_changed", body, 0);
}

static int handle_ui_touch_tone(int fd, struct agent_runtime *runtime, const struct request *request)
{
    char header[8];
    if (!client_is_loopback(fd)) { send_loopback_required(fd); return 1; }
    if (header_value(request, "origin", header, sizeof(header))
        || !header_value(request, "x-c300x-ui", header, sizeof(header)) || strcmp(header, "1")) {
        send_json(fd, 403, "Forbidden", "{\"ok\":false,\"error\":\"ui_header_required\"}\n");
        return 1;
    }
    return c300x_touch_tone_handle_ui(&runtime->touch_tone, fd, request);
}

static int handle_ui_alerts(int fd, struct agent_runtime *runtime, const struct request *request)
{
    char header[32];
    if (!client_is_loopback(fd)) { send_loopback_required(fd); return 1; }
    if (header_value(request, "origin", header, sizeof(header))
        || !header_value(request, "x-c300x-gui", header, sizeof(header)) || strcmp(header, "alerts-v1")) {
        send_json(fd, 403, "Forbidden", "{\"ok\":false,\"error\":\"gui_header_required\"}\n");
        return 1;
    }
    if (!strcmp(request->path, "/ui/display/wake")) {
        if (strcmp(request->method, "POST") || request->body_len || request->query[0]) {
            send_json(fd, 400, "Bad Request", "{\"ok\":false}\n");
            return 1;
        }
        dispatch_event_internal(runtime->config, runtime, "display.wake", "{}", 30, 0, 0);
        send_json(fd, 200, "OK", "{\"ok\":true}\n");
        return 1;
    }
    if (c300x_display_alerts_handle_ui(&runtime->display_alerts, fd, request)) return 1;
    int state = 0;
    if (header_value(request, "x-c300x-screen", header, sizeof(header)))
        state = !strcmp(header, "on") ? 1 : !strcmp(header, "off") ? -1 : 0;
    if (state != runtime->display_alerts.screen_state) {
        runtime->display_alerts.screen_state = state;
        dispatch_event_internal(runtime->config, runtime, "display.screen_changed", "{}", 10, 0, 0);
    }
    return 0;
}

static void handle_ringer_get(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime
)
{
    char body[2048];
    char error[C300X_MAX_ERROR_LEN];
    int muted, volume;
    if (runtime->ringer_control.client_fd >= 0 && !c300x_openwebnet_async_owns(&runtime->openwebnet)) {
        send_json(client_fd, 409, "Conflict", "{\"ok\":false,\"error\":\"ringer_gui_busy\"}\n");
        return;
    }
    if (!c300x_ringer_read_json(config, body, sizeof(body), &muted, &volume, error, sizeof(error))) {
        if (c300x_openwebnet_deferred()) return;
        remember_ringer_muted(runtime, -1, NULL, NULL);
        remember_ringer_volume(runtime, -1, NULL);
        send_device_error(client_fd, error);
        return;
    }
    if (ringer_mute_is_ring_answer_transition(runtime, muted == 1)) {
        /* The device mutes the ringer while a ring is answered; that is not the setting. */
        char volume_raw[C300X_MAX_FRAME_LEN];
        c300x_json_string_field(body, "volume_raw", volume_raw, sizeof(volume_raw));
        remember_ringer_volume(runtime, volume, volume_raw[0] ? volume_raw : NULL);
        c300x_ringer_report_setting(body, sizeof(body), !runtime->ringer_muted_state.known ? -1
                                    : !!runtime->ringer_muted_state.last_valid);
    } else {
        remember_ringer_status(runtime, body, muted, volume);
    }
    c300x_ringer_status(&runtime->ringer_control, client_fd, body);
}

static int handle_ringer_post(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const char *request_body,
    int gui_confirmed
)
{
    char muted_reply[C300X_MAX_FRAME_LEN];
    char volume_reply[C300X_MAX_FRAME_LEN];
    char volume_readback_reply[C300X_MAX_FRAME_LEN];
    char error[C300X_MAX_ERROR_LEN];
    char body[2048];
    char muted_reply_json[C300X_JSON_QUOTED_LEN(C300X_MAX_FRAME_LEN)];
    char volume_reply_json[C300X_JSON_QUOTED_LEN(C300X_MAX_FRAME_LEN)];
    char volume_readback_reply_json[C300X_JSON_QUOTED_LEN(C300X_MAX_FRAME_LEN)];
    char command[64];
    int muted = -1;
    int enabled;
    int has_muted;
    int volume = 0;
    int has_volume;
    int muted_readback = 0;
    int volume_readback = 0;
    int written;

    muted_reply_json[0] = '\0';
    volume_reply_json[0] = '\0';
    volume_readback_reply_json[0] = '\0';

    if (c300x_call_volume_post(&runtime->ringer_control, client_fd, request_body)) return 1;
    has_muted = c300x_json_bool_field(request_body, "muted", &muted);
    if (!has_muted) {
        if (c300x_json_bool_field(request_body, "enabled", &enabled)) {
            muted = !enabled;
            has_muted = 1;
        }
    }
    has_volume = c300x_json_int_field(request_body, "volume", &volume);
    if (has_muted && !c300x_device_display_features()) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"ringer_mute_unsupported\"}\n");
        return 1;
    }
    if (!has_muted && !has_volume) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"ringer_muted_required\"}\n");
        return 1;
    }
    if (has_volume && (volume < C300X_RINGER_VOLUME_MIN || volume > C300X_RINGER_VOLUME_MAX)) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_ringer_volume\"}\n");
        return 1;
    }
    /* Not asked again once this request has a command out: it is answered for that one. */
    if (!gui_confirmed && (runtime->ringer_control.client_fd >= 0 || runtime->ringer_control.volume_writer_fd >= 0)
        && runtime->ringer_control.volume_writer_fd != client_fd) {
        send_json(client_fd, 409, "Conflict", "{\"ok\":false,\"error\":\"ringer_gui_busy\"}\n");
        return 1;
    }

    if (has_volume && !gui_confirmed && runtime->ringer_control.volume_writer_fd != client_fd
        && (!c300x_device_display_features() || runtime->ringer_control.gui_fd < 0
            || !runtime->ringer_control.volume_supported)) {
        send_json(client_fd, 503, "Unavailable", "{\"ok\":false,\"error\":\"ringer_gui_unavailable\"}\n");
        return 1;
    }
    /* Read the before-value once, never in response to a volume-only GUI ack. */
    if (!gui_confirmed && ((has_muted && !runtime->ringer_muted_state.known)
        || (has_volume && !runtime->ringer_volume_state.known))) {
        int baseline_muted, baseline_volume;
        if (!c300x_ringer_read_json(config, body, sizeof(body), &baseline_muted, &baseline_volume, error, sizeof(error))) {
            send_device_error(client_fd, error);
            return 1;
        }
        remember_ringer_status(runtime, body, baseline_muted, baseline_volume);
        if ((has_muted && baseline_muted < 0) || (has_volume && baseline_volume < 0)) {
            send_json(client_fd, 503, "Unavailable", "{\"ok\":false,\"error\":\"ringer_baseline_unavailable\"}\n");
            return 1;
        }
    }

    if (has_muted) {
        if (!gui_confirmed) {
            struct c300x_ringer_command pending = {muted, has_volume, volume};
            c300x_ringer_control_request(&runtime->ringer_control, client_fd, &pending);
            return 0;
        }
        if (!c300x_openwebnet_send(config, "*#8**33##", muted_reply, sizeof(muted_reply), error, sizeof(error))) {
            remember_ringer_muted(runtime, -1, NULL, NULL);
            send_device_error(client_fd, error);
            return 1;
        }
        /* Never override the GUI's audio-state priorities with a raw write. */
        if (!c300x_ringer_muted_from_reply(muted_reply, &muted_readback)) {
            remember_ringer_muted(runtime, -1, muted_reply, NULL);
            send_json(client_fd, 502, "Bad Gateway", "{\"ok\":false,\"error\":\"ringer_readback_failed\"}\n");
            return 1;
        }
        if (muted_readback != muted) {
            /* The stock GUI queues its write on a Qt timer; await its state event. */
            return 0;
        }
        remember_ringer_muted(runtime, muted_readback, muted_reply, "gui_command");
        c300x_json_string(muted_reply, muted_reply_json, sizeof(muted_reply_json));
    }

    if (has_volume && (has_muted || !gui_confirmed)) {
        snprintf(command, sizeof(command), "*#8**#41*%d##", c300x_ringer_volume_to_openwebnet_code(volume));
        if (!c300x_openwebnet_write_readback(
            config,
            command,
            C300X_RINGER_VOLUME_SETTLE_MS,
            "*#8**41##",
            volume_reply,
            sizeof(volume_reply),
            volume_readback_reply,
            sizeof(volume_readback_reply),
            error,
            sizeof(error)
        )) {
            /* A volume-only exchange belongs to the original API worker. */
            if (c300x_openwebnet_deferred()) {
                if (!gui_confirmed && c300x_openwebnet_async_owns(&runtime->openwebnet))
                    runtime->ringer_control.volume_writer_fd = client_fd;
                return 1;
            }
            remember_ringer_volume(runtime, -1, NULL);
            send_device_error(client_fd, error);
            return 1;
        }
        c300x_json_string(volume_reply, volume_reply_json, sizeof(volume_reply_json));
        c300x_json_string(volume_readback_reply, volume_readback_reply_json, sizeof(volume_readback_reply_json));
        if (!c300x_ringer_volume_from_reply(volume_readback_reply, &volume_readback)) {
            remember_ringer_volume(runtime, -1, volume_readback_reply);
            written = snprintf(
                body,
                sizeof(body),
                "{\"ok\":false,\"error\":\"ringer_volume_readback_failed\",\"raw\":%s,\"volume_raw\":%s}\n",
                volume_reply_json,
                volume_readback_reply_json
            );
            if (written < 0 || (size_t)written >= sizeof(body)) goto response_too_large;
            send_json(client_fd, 502, "Bad Gateway", body);
            return 1;
        }
        remember_ringer_volume(runtime, volume_readback, volume_readback_reply);
        if (volume_readback != volume) {
            written = snprintf(
                body,
                sizeof(body),
                "{\"ok\":false,\"error\":\"ringer_volume_not_applied\",\"expected\":%d,\"volume\":%d,\"raw\":%s,\"volume_raw\":%s}\n",
                volume,
                volume_readback,
                volume_reply_json,
                volume_readback_reply_json
            );
            if (written < 0 || (size_t)written >= sizeof(body)) goto response_too_large;
            send_json(client_fd, 409, "Conflict", body);
            return 1;
        }
    }

    if (!gui_confirmed) {
        struct c300x_ringer_command pending = {-1, 1, volume};
        c300x_ringer_control_request(&runtime->ringer_control, client_fd, &pending);
        if (runtime->ringer_control.client_fd == client_fd) {
            snprintf(runtime->ringer_control.volume_reply, sizeof(runtime->ringer_control.volume_reply), "%s", volume_reply);
            snprintf(runtime->ringer_control.volume_readback, sizeof(runtime->ringer_control.volume_readback), "%s", volume_readback_reply);
        }
        return 0;
    }
    if (has_volume && !has_muted) {
        c300x_json_string(runtime->ringer_control.volume_reply, volume_reply_json, sizeof(volume_reply_json));
        c300x_json_string(runtime->ringer_control.volume_readback, volume_readback_reply_json, sizeof(volume_readback_reply_json));
    }
    if (!has_volume) {
        written = snprintf(
            body,
            sizeof(body),
            "{\"ok\":true,\"muted\":%s,\"raw\":%s}\n",
            muted_readback ? "true" : "false",
            muted_reply_json
        );
    } else if (!has_muted) {
        written = snprintf(body, sizeof(body), "{\"ok\":true,\"volume\":%d,\"raw\":%s,\"volume_raw\":%s}\n",
                           volume, volume_reply_json, volume_readback_reply_json);
    } else {
        written = snprintf(
            body,
            sizeof(body),
            "{\"ok\":true,\"muted\":%s,\"volume\":%d,\"raw\":%s,\"muted_raw\":%s,\"volume_raw\":%s}\n",
            muted_readback ? "true" : "false",
            volume,
            volume_reply_json,
            muted_reply_json,
            volume_readback_reply_json
        );
    }
    if (written < 0 || (size_t)written >= sizeof(body)) goto response_too_large;
    send_json(client_fd, 200, "OK", body);
    return 1;

response_too_large:
    send_json(client_fd, 502, "Bad Gateway", "{\"ok\":false,\"error\":\"ringer_response_too_large\"}\n");
    return 1;
}

static int apply_gui_ringer_command(int client_fd, const struct c300x_ringer_command *command, void *ctx)
{
    struct agent_runtime *runtime = ctx;
    char body[96];
    if (command->muted < 0) {
        snprintf(body, sizeof(body), "{\"volume\":%d}", command->volume);
    } else if (command->has_volume) {
        snprintf(body, sizeof(body), "{\"muted\":%s,\"volume\":%d}",
                 command->muted ? "true" : "false", command->volume);
    } else {
        snprintf(body, sizeof(body), "{\"muted\":%s}", command->muted ? "true" : "false");
    }
    return handle_ringer_post(client_fd, runtime->config, runtime, body, 1);
}

static int handle_ui_ringer_next(int client_fd, struct agent_runtime *runtime, const struct request *request)
{
    char header[32];
    if (!client_is_loopback(client_fd)) {
        send_loopback_required(client_fd);
        return 1;
    }
    /* A custom header prevents browser cross-origin GETs from consuming commands. */
    if (!header_value(request, "x-c300x-gui", header, sizeof(header)) || strcmp(header, "ringer-v1") != 0) {
        send_json(client_fd, 403, "Forbidden", "{\"ok\":false,\"error\":\"ringer_gui_header_required\"}\n");
        return 1;
    }
    return c300x_ringer_control_next(&runtime->ringer_control, client_fd, request->query,
                                   apply_gui_ringer_command, runtime);
}

static void handle_restart_agent(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    if (!maintenance_authorized(config, request)) {
        send_maintenance_unauthorized(client_fd);
        return;
    }
    if (!maintenance_auth_available(config)) {
        send_json(client_fd, 404, "Not Found", "{\"ok\":false,\"error\":\"maintenance_disabled\"}\n");
        return;
    }
    if (!confirm_matches(request, "restart_agent")) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"maintenance_confirmation_required\"}\n");
        return;
    }
    int only_if_idle = 0;
    (void)c300x_json_bool_field(request->body, "only_if_idle", &only_if_idle);
    const struct c300x_station_activity activity = station_activity(runtime);
    if (only_if_idle && c300x_station_busy(&activity)) {
        send_json(client_fd, 409, "Conflict", "{\"ok\":false,\"error\":\"station_busy\"}\n");
        return;
    }
    if (access(C300X_AGENT_INIT_SCRIPT, X_OK) != 0) {
        send_json(client_fd, 502, "Bad Gateway", "{\"ok\":false,\"error\":\"maintenance_command_failed\"}\n");
        return;
    }
    if (!c300x_run_detached_command(C300X_AGENT_INIT_SCRIPT, "restart", 500)) {
        send_json(client_fd, 502, "Bad Gateway", "{\"ok\":false,\"error\":\"maintenance_command_failed\"}\n");
        return;
    }
    send_json(client_fd, 202, "Accepted", "{\"ok\":true,\"action\":\"restart_agent\",\"scheduled\":true}\n");
}

static void handle_api_request(
    int client_fd,
    struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    if (strcmp(request->method, "GET") == 0 && (
        strcmp(request->path, "/") == 0
        || strcmp(request->path, "/setup") == 0
    )) {
        if (config->api_no_auth) {
            c300x_http_setup_page(client_fd);
        } else {
            send_json(client_fd, 404, "Not Found", "{\"ok\":false,\"error\":\"setup_disabled\"}\n");
        }
        return;
    }
    {
        /* With noAuth a LAN web page could otherwise open the door. */
        char origin[256] = "", host[256] = "", content_type[128] = "";
        (void)header_value(request, "origin", origin, sizeof(origin));
        (void)header_value(request, "host", host, sizeof(host));
        (void)header_value(request, "content-type", content_type, sizeof(content_type));
        if (!c300x_http_cross_site_safe(request->method, origin, host, content_type)) {
            send_json(client_fd, 403, "Forbidden", "{\"ok\":false,\"error\":\"cross_site_request\"}\n");
            return;
        }
    }

    if (strcmp(request->method, "GET") == 0 && strcmp(request->path, "/api/v1/health") == 0) {
        send_json(client_fd, 200, "OK", "{\"ok\":true,\"agent\":\"native-c\",\"version\":\"" C300X_NATIVE_AGENT_VERSION "\"}\n");
        return;
    }
    if (c300x_http_identity_route(client_fd, config, request)) {
        return;
    }

    if (strcmp(request->method, "POST") == 0
        && strncmp(request->path, "/api/v1/maintenance/", sizeof("/api/v1/maintenance/") - 1) == 0
        && (c300x_http_maintenance_busy(&runtime->maintenance)
            || c100x_activation_writing(&runtime->c100x_activation))) {
        if (!api_request_authorized(config, request)) {
            send_auth_required(client_fd);
        } else if (!maintenance_authorized(config, request)) {
            send_maintenance_unauthorized(client_fd);
        } else {
            send_json(client_fd, 409, "Conflict", "{\"ok\":false,\"error\":\"maintenance_busy\"}\n");
        }
        return;
    }
    if (strcmp(request->path, "/api/v1/maintenance/auth") == 0) {
        if (strcmp(request->method, "GET") == 0) {
            if (!auth_config_read_authorized(config, request)) {
                send_maintenance_unauthorized(client_fd);
                return;
            }
            handle_auth_config_get(client_fd, config, request);
            return;
        }
        if (strcmp(request->method, "POST") == 0) {
            handle_auth_config_post(client_fd, config, runtime, request);
            return;
        }
    }

    if (!api_request_authorized(config, request)) {
        send_auth_required(client_fd);
        return;
    }
    runtime->home_assistant_request_ms = c300x_monotonic_ms();

    if (!strcmp(request->method, "GET") && !strcmp(request->path, "/api/v1/station/inventory")) {
        if (!api_bearer_authorized(config, request)) send_auth_required(client_fd);
        else c300x_station_inventory_get(client_fd);
        return;
    }

    if (strcmp(request->method, "POST") == 0
        && strncmp(request->path, "/api/v1/maintenance/", sizeof("/api/v1/maintenance/") - 1) == 0
        && !c300x_device_identity_allows_writes()) {
        if (!maintenance_authorized(config, request)) {
            send_maintenance_unauthorized(client_fd);
        } else {
            send_json(client_fd, 409, "Conflict", "{\"ok\":false,\"error\":\"device_model_incompatible\"}\n");
        }
        return;
    }

    const struct c300x_station_activity activity = station_activity(runtime);
    if (c300x_http_maintenance_route(&runtime->maintenance, client_fd, config, request)
        || c300x_http_device_user_route(&runtime->maintenance, client_fd, config, request)
        || c300x_http_display_channel_route(&runtime->maintenance, client_fd, config, request)
        || c300x_http_wlan_filter(&runtime->maintenance, client_fd, config, request)
        || c300x_http_audio_codec_route(&runtime->maintenance, client_fd, config,
            runtime->audio_codec_running_state, request, c300x_run_detached_command)
        || c300x_http_camera_quality_route(&runtime->maintenance, client_fd, config, runtime->video, request,
            c300x_run_detached_command)
        || c300x_http_service_commands_route(&runtime->maintenance, client_fd, config, request,
            c300x_run_detached_command, &activity)
        || c300x_http_mic_capture_route(&runtime->mic, &runtime->announce, runtime->video, client_fd, request)
        || c300x_http_announce_route(&runtime->announce, client_fd, request)
        || c300x_http_livecam_route(&runtime->livecam, client_fd, request)
        || c300x_http_panel_audio(&runtime->announce, &runtime->livecam, &runtime->calls, client_fd, request)
        || c300x_http_panel_route(&runtime->livecam, client_fd, request)
        || c300x_http_wifi_route(config, client_fd, request)
        || c300x_http_busy_tone_route(client_fd, request)
        || c100x_display_route(&runtime->c100x_activation, client_fd, config, request)) {
        return;
    }

    if (strcmp(request->method, "GET") == 0 && strcmp(request->path, "/api/v1/capabilities") == 0) {
        api_capabilities(client_fd, config, runtime);
        return;
    }
    if (request->method[0]=='G'&&!strcmp(request->path, "/api/v1/self-test")) {
        c300x_self_test_send_response(client_fd, config, runtime?runtime->video:NULL);
        return;
    }
    if (strcmp(request->method, "GET") == 0 && strcmp(request->path, "/api/v1/state") == 0) {
        api_state(client_fd, config, runtime);
        return;
    }
    if (strcmp(request->method, "GET") == 0 && strcmp(request->path, "/api/v1/display-bridge") == 0) {
        handle_display_bridge_status(client_fd, config, runtime);
        return;
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, "/api/v1/display-bridge") == 0) {
        handle_display_bridge_post(client_fd, runtime, config, request);
        return;
    }
    if (
        strcmp(request->method, "POST") == 0
        && strcmp(request->path, "/api/v1/display-bridge/events") == 0
    ) {
        handle_display_bridge_event_post(client_fd, config, runtime, request);
        return;
    }
    if (strcmp(request->method, "GET") == 0 && strcmp(request->path, "/api/v1/events/recent") == 0) {
        handle_recent_events_get(client_fd, runtime);
        return;
    }
    if (strcmp(request->method, "GET") == 0 && strcmp(request->path, "/api/v1/events/subscriptions") == 0) {
        handle_subscriptions_get(client_fd, runtime);
        return;
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, "/api/v1/events/subscriptions") == 0) {
        handle_subscriptions_post(client_fd, runtime, config, request);
        return;
    }
    if (strncmp(request->path, "/api/v1/events/subscriptions/", strlen("/api/v1/events/subscriptions/")) == 0) {
        const char *id = request->path + strlen("/api/v1/events/subscriptions/");
        if (strcmp(request->method, "DELETE") == 0) {
            handle_subscription_delete(client_fd, runtime, id);
            return;
        }
    }
    if (strcmp(request->method, "GET") == 0 && strcmp(request->path, "/api/v1/system/metrics") == 0) {
        handle_system_metrics(client_fd, runtime);
        return;
    }
    if (strcmp(request->method, "GET") == 0 && strcmp(request->path, "/api/v1/diagnostics") == 0) {
        handle_diagnostics_get(client_fd, runtime);
        return;
    }
    struct c300x_activation_routes activations = activation_routes(config, runtime);
    if (c300x_http_activations_route(client_fd, &activations, request)) {
        return;
    }
    if (strcmp(request->method, "GET") == 0 && strcmp(request->path, "/api/v1/smartphone-forwarding") == 0) {
        handle_smartphone_get(client_fd, config, runtime);
        return;
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, "/api/v1/smartphone-forwarding") == 0) {
        handle_smartphone_post(client_fd, config, runtime, request);
        return;
    }
    if (!strcmp(request->path, "/api/v1/display/brightness")) {
        if (!api_bearer_authorized(config, request)) {
            send_auth_required(client_fd);
            return;
        }
        char firmware[C300X_MAX_VERSION_LEN];
        resolve_device_firmware(firmware, sizeof(firmware));
        c300x_brightness_api(client_fd, request, firmware, &runtime->display_alerts);
        return;
    }
    if (strcmp(request->path, "/api/v1/display/touch-tone") == 0) {
        c300x_touch_tone_handle_api(&runtime->touch_tone, client_fd, request);
        return;
    }
    if (strcmp(request->path, "/api/v1/video/picture") == 0) {
        picture_request(&runtime->ringer_control, &runtime->video_control, runtime->video, client_fd, request);
        return;
    }
    if (!strcmp(request->path, "/api/v1/display/alert") || !strcmp(request->path, "/api/v1/display/smart-home")
        || !strcmp(request->path, "/api/v1/display/screen")) {
        c300x_display_alerts_handle_api(&runtime->display_alerts, client_fd, request);
        return;
    }
    if (strcmp(request->method, "GET") == 0 && strcmp(request->path, "/api/v1/ringer") == 0) {
        if (!strcmp(request->query, "call_volumes=1"))
            c300x_ringer_status(&runtime->ringer_control, client_fd, NULL);
        else handle_ringer_get(client_fd, config, runtime);
        return;
    }
    if (
        strcmp(request->method, "GET") == 0
        && (strcmp(request->path, "/api/v1/video/doorbell") == 0
            || strcmp(request->path, "/api/v1/video/doorbell/status") == 0)
    ) {
        handle_doorbell_video_get(client_fd, config, runtime);
        return;
    }
    if (strcmp(request->method, "GET") == 0 && strcmp(request->path, "/api/v1/video/doorbell/snapshot") == 0) {
        handle_doorbell_snapshot(client_fd, request);
        return;
    }
    struct c300x_call_routes call_routes = {&runtime->calls, &runtime->video_control, runtime->video,
                                            &runtime->openwebnet};
    if (c300x_http_calls_route(client_fd, &call_routes, request)) {
        return;
    }
    if (c300x_try_handle_doorbell_video_audio_settings_route(
            client_fd,
            request->method,
            request->path,
            request->body
        )
        || c300x_http_hum_learn_route(client_fd, runtime->video, request->method, request->path, request->body)
    ) {
        return;
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, "/api/v1/video/doorbell/actions/stop") == 0) {
        c300x_http_doorbell_video_stop(client_fd, &runtime->video_control, runtime->video);
        return;
    }
    if (
        strcmp(request->method, "GET") == 0
        && (strcmp(request->path, "/api/v1/calls/doorbell") == 0
            || strcmp(request->path, "/api/v1/calls/doorbell/status") == 0)
    ) {
        c300x_http_doorbell_call_get(client_fd, config->video_enabled, runtime != NULL ? runtime->video : NULL);
        return;
    }
    if (
        strcmp(request->method, "GET") == 0
        && (strcmp(request->path, "/api/v1/calls/home") == 0
            || strcmp(request->path, "/api/v1/calls/home/status") == 0)
    ) {
        handle_home_call_get(client_fd, config, runtime);
        return;
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, "/api/v1/calls/home/actions/start") == 0) {
        c300x_http_home_call_start(client_fd, &runtime->video_control, runtime->video, request);
        return;
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, "/api/v1/calls/home/actions/stop") == 0) {
        c300x_http_home_call_stop(client_fd, &runtime->video_control, runtime->video);
        return;
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, "/api/v1/ringer") == 0) {
        handle_ringer_post(client_fd, config, runtime, request->body, 0);
        return;
    }
    if (c300x_answering_route_refused(client_fd, request)) return;
    if (strcmp(request->method, "GET") == 0 && strcmp(request->path, "/api/v1/answering-machine") == 0) {
        handle_answering_get(client_fd, config);
        return;
    }
    if (strcmp(request->method, "GET") == 0 && strcmp(request->path, "/api/v1/answering-machine/messages") == 0) {
        handle_answering_messages_get(client_fd, config, runtime);
        return;
    }
    if (strncmp(request->path, "/api/v1/answering-machine/messages/", strlen("/api/v1/answering-machine/messages/")) == 0) {
        const char *message_id = request->path + strlen("/api/v1/answering-machine/messages/");
        const char *suffix = strstr(message_id, "/video");
        if (strcmp(request->method, "GET") == 0 && suffix != NULL && suffix[6] == '\0') {
            char decoded_message_id[C300X_MAX_VOICEMAIL_ID_LEN];
            size_t id_len = (size_t)(suffix - message_id);
            if (id_len >= sizeof(decoded_message_id)) {
                send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_message_id\"}\n");
                return;
            }
            memcpy(decoded_message_id, message_id, id_len);
            decoded_message_id[id_len] = '\0';
            handle_answering_message_video_get(client_fd, runtime, decoded_message_id);
            return;
        }
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, "/api/v1/answering-machine/messages/actions/delete") == 0) {
        handle_answering_message_delete(client_fd, config, runtime, request);
        return;
    }
    if (strcmp(request->method, "GET") == 0 && strcmp(request->path, "/api/v1/memos") == 0) {
        handle_memos_get(client_fd, runtime);
        return;
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, "/api/v1/memos/text/actions/create") == 0) {
        handle_text_memo_create(client_fd, config, runtime, request);
        return;
    }
    if (strncmp(request->path, "/api/v1/memos/voice/", strlen("/api/v1/memos/voice/")) == 0) {
        const char *memo_entry = request->path + strlen("/api/v1/memos/voice/");
        const char *suffix = strstr(memo_entry, "/audio");
        if (strcmp(request->method, "GET") == 0 && suffix != NULL && suffix[6] == '\0') {
            char decoded_memo_entry[C300X_MAX_VOICEMAIL_ID_LEN];
            size_t id_len = (size_t)(suffix - memo_entry);
            if (id_len >= sizeof(decoded_memo_entry)) {
                send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_memo_id\"}\n");
                return;
            }
            percent_decode_query_value(
                memo_entry,
                memo_entry + id_len,
                decoded_memo_entry,
                sizeof(decoded_memo_entry)
            );
            handle_memo_audio_get(client_fd, runtime, decoded_memo_entry);
            return;
        }
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, "/api/v1/memos/actions/delete") == 0) {
        handle_memos_delete(client_fd, config, runtime, request);
        return;
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, "/api/v1/answering-machine") == 0) {
        handle_answering_post(client_fd, config, request);
        return;
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, "/api/v1/maintenance/agent/actions/restart") == 0) {
        handle_restart_agent(client_fd, config, runtime, request);
        return;
    }
    if (strcmp(request->path, "/api/v1/maintenance/update/status") == 0) {
        if (strcmp(request->method, "GET") == 0) {
            handle_agent_update_status(client_fd, config, request);
            return;
        }
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, "/api/v1/maintenance/update/prepare") == 0) {
        handle_agent_update_prepare(client_fd, config, runtime, request);
        return;
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, C300X_UPDATE_FILE_PATH) == 0) {
        handle_agent_update_file(client_fd, config, runtime, request);
        return;
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, "/api/v1/maintenance/update/apply") == 0) {
        handle_agent_update_apply(client_fd, config, runtime, request);
        return;
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, "/api/v1/maintenance/config/actions/normalize") == 0) {
        handle_config_normalize(client_fd, config, runtime, request);
        return;
    }
    if (strcmp(request->method, "POST") == 0 && strcmp(request->path, "/api/v1/maintenance/mqtt/actions/migrate-legacy") == 0) {
        handle_mqtt_migrate_legacy_post(client_fd, config, runtime, request);
        return;
    }
    if (strcmp(request->path, "/api/v1/maintenance/mqtt") == 0) {
        if (strcmp(request->method, "GET") == 0) {
            if (!maintenance_authorized(config, request)) {
                send_maintenance_unauthorized(client_fd);
                return;
            }
            handle_mqtt_status(client_fd, config, runtime);
            return;
        }
        if (strcmp(request->method, "POST") == 0) {
            handle_mqtt_post(client_fd, config, runtime, request);
            return;
        }
    }
    if (strcmp(request->path, "/api/v1/maintenance/legacy-mqtt") == 0) {
        if (strcmp(request->method, "GET") == 0) {
            if (!maintenance_authorized(config, request)) {
                send_maintenance_unauthorized(client_fd);
                return;
            }
            handle_legacy_mqtt_status(client_fd, config);
            return;
        }
        if (strcmp(request->method, "POST") == 0) {
            handle_legacy_mqtt_post(client_fd, config, runtime, request);
            return;
        }
    }
    if (c300x_firewall_route(&runtime->maintenance, client_fd, config, request)) {
        return;
    }
    if (strcmp(request->path, "/api/v1/maintenance/video-resolution") == 0) {
        handle_video_resolution(client_fd, config, runtime, request);
        return;
    }
    send_json(client_fd, 501, "Not Implemented", "{\"ok\":false,\"error\":\"not_implemented\"}\n");
}

static int handle_ui_request(
    int client_fd,
    struct c300x_config *config,
    struct agent_runtime *runtime,
    struct request *request
)
{
    if (!strcmp(request->path, "/ui/star-key/pressed") || !strcmp(request->path, "/ui/star-key/released")) {
        char header[32], firmware[C300X_MAX_VERSION_LEN];
        if (!client_is_loopback(client_fd) || strcmp(request->method, "POST")
            || !header_value(request, "x-c300x-gui", header, sizeof(header)) || strcmp(header, "star-v1")) {
            send_json(client_fd, 403, "Forbidden", "{\"ok\":false}\n");
            return 1;
        }
        resolve_device_firmware(firmware, sizeof(firmware));
        if (!config->maintenance_qml_patch_enabled ||
            !(c300x_device_firmware_features(firmware) & C300X_STATION_STAR_KEY)) {
            send_json(client_fd, 404, "Not Found", "{\"ok\":false}\n");
            return 1;
        }
        dispatch_event_internal(config, runtime, !strcmp(request->path, "/ui/star-key/pressed")
            ? "star_key.pressed" : "star_key.released", "{}", 30, 0, 0);
        send_json(client_fd, 200, "OK", "{\"ok\":true}\n");
        return 1;
    }
    if (!strcmp(request->path, "/ui/c100x/presence/next") || !strcmp(request->path, "/ui/c100x/presence/status")
        || !strcmp(request->path, "/ui/c100x/presence/probe"))
        return c100x_gui_presence_route(&runtime->c100x_presence, client_fd, request, client_is_loopback(client_fd));
    if (!strncmp(request->path, "/ui/maintenance", sizeof("/ui/maintenance") - 1))
        return c300x_display_maintenance(&runtime->maintenance, client_fd, config, request,
            c100x_activation_writing(&runtime->c100x_activation), c300x_run_detached_command);
    if (strcmp(request->path, "/ui/preferences") == 0) {
        c300x_http_ui_preferences(client_fd, config, request, client_is_loopback(client_fd));
        return 1;
    }
    if (strcmp(request->path, "/ui/touch-tone/next") == 0 || strcmp(request->path, "/ui/touch-tone/state") == 0)
        return handle_ui_touch_tone(client_fd, runtime, request);
    if (!strcmp(request->path, "/ui/alerts/next") || !strcmp(request->path, "/ui/display/wake"))
        return handle_ui_alerts(client_fd, runtime, request);
    if (!strcmp(request->path, "/ui/dashboard-touch"))
        return c300x_dashboard_touch_route(client_fd, request, client_is_loopback(client_fd)
            && runtime->livecam.state == C300X_LIVECAM_PLAYING ? runtime->livecam.touch_view : NULL, config);
    if (c300x_http_livecam_ui(&runtime->livecam, client_fd, request, client_is_loopback(client_fd))
        || c300x_http_panel_ui(&runtime->livecam, client_fd, request, client_is_loopback(client_fd)))
        return 1;
    if (strcmp(request->method, "GET") != 0) {
        send_json(client_fd, 405, "Method Not Allowed", "{\"ok\":false,\"error\":\"method_not_allowed\"}\n");
        return 1;
    }

    if (strcmp(request->method, "GET") == 0 && strcmp(request->path, "/health") == 0) {
        send_json(client_fd, 200, "OK", "{\"ok\":true,\"bridge\":\"native-c\",\"version\":\"" C300X_NATIVE_AGENT_VERSION "\"}\n");
        return 1;
    }

    if (strcmp(request->path, "/ui/status") == 0) {
        char body[512];
        char firmware[64];

        resolve_device_firmware(firmware, sizeof(firmware));
        if (!client_is_loopback(client_fd)) {
            send_loopback_required(client_fd);
        } else if (c300x_ui_status_json(C300X_NATIVE_AGENT_VERSION, firmware, display_bridge_webhook_url(config, runtime),
                runtime->home_assistant_connected_this_run, runtime->display_bridge_disabled,
                (long)runtime->home_assistant_last_seen_monotonic,
                (long)c300x_monotonic_seconds(), body, sizeof(body))) {
            send_json(client_fd, 200, "OK", body);
        } else {
            send_response_too_large(client_fd);
        }
        return 1;
    }

    if (strcmp(request->path, "/ui/memos") == 0) {
        if (!client_is_loopback(client_fd)) {
            send_loopback_required(client_fd);
            return 1;
        }
        handle_memos_get(client_fd, runtime);
        return 1;
    }

    if (strcmp(request->path, "/ui/answering-machine/messages") == 0) {
        if (!client_is_loopback(client_fd)) {
            send_loopback_required(client_fd);
            return 1;
        }
        handle_answering_messages_get(client_fd, config, runtime);
        return 1;
    }

    if (strcmp(request->path, "/ui/events/status") == 0) {
        if (!client_is_loopback(client_fd)) {
            send_loopback_required(client_fd);
            return 1;
        }
        handle_ui_events_status(client_fd, runtime);
        return 1;
    }

    if (strcmp(request->path, "/ui/events/next") == 0) {
        if (!client_is_loopback(client_fd)) {
            send_loopback_required(client_fd);
            return 1;
        }
        return handle_ui_events_next(client_fd, runtime, request);
    }

    if (strcmp(request->path, "/ui/ringer/next") == 0) {
        return handle_ui_ringer_next(client_fd, runtime, request);
    }

    if (strcmp(request->path, "/ui/media-closed") == 0) {
        if (!client_is_loopback(client_fd)) {
            send_loopback_required(client_fd);
            return 1;
        }
        handle_ui_media_closed(client_fd, config, runtime);
        return 1;
    }

    if (!display_bridge_active(config, runtime)) {
        send_json(client_fd, 404, "Not Found", "{\"ok\":false,\"error\":\"display_bridge_disabled\"}\n");
        return 1;
    }
    if (!client_is_loopback(client_fd)) {
        send_loopback_required(client_fd);
        return 1;
    }

    if (strcmp(request->path, "/ui/state") == 0 || strcmp(request->path, "/ui/alarm/status") == 0) {
        forward_to_homeassistant(client_fd, config, runtime, "{\"type\":\"status\"}");
        return 1;
    }

    if (strcmp(request->path, "/homeassistant") == 0) {
        handle_ui_homeassistant(client_fd, config, runtime, request);
        return 1;
    }
    if (strcmp(request->path, "/ui/action") == 0) {
        handle_ui_action(client_fd, config, runtime, request);
        return 1;
    }
    if (strcmp(request->path, "/ui/alarm/command") == 0) {
        handle_ui_alarm_command(client_fd, config, runtime, request);
        return 1;
    }
    send_json(client_fd, 404, "Not Found", "{\"ok\":false,\"error\":\"not_found\"}\n");
    return 1;
}

static void handle_ui_homeassistant(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    enum c300x_ui_homeassistant_payload_result payload_result;
    char payload[8192];

    payload_result = c300x_ui_homeassistant_build_payload(
        request->query,
        payload,
        sizeof(payload)
    );
    if (payload_result == C300X_UI_HOMEASSISTANT_PAYLOAD_UNSUPPORTED) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"unsupported_dashboard_command\"}\n");
        return;
    }
    if (payload_result == C300X_UI_HOMEASSISTANT_PAYLOAD_INVALID_ACTION_ID) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_action_id\"}\n");
        return;
    }
    if (payload_result == C300X_UI_HOMEASSISTANT_PAYLOAD_TOO_LARGE) {
        send_response_too_large(client_fd);
        return;
    }
    forward_to_homeassistant(client_fd, config, runtime, payload);
}

static void handle_ui_action(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    char action_id[128];
    char payload[256];
    query_param_value(request->query, "id", action_id, sizeof(action_id));
    if (action_id[0] == '\0' || !validate_action_id(action_id)) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_action_id\"}\n");
        return;
    }
    snprintf(payload, sizeof(payload), "{\"type\":\"action\",\"action_id\":\"%s\"}", action_id);
    forward_to_homeassistant(client_fd, config, runtime, payload);
}

static void handle_ui_alarm_command(
    int client_fd,
    const struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    char command[32];
    char code[64];
    char force_text[8];
    char check_text[8];
    char payload[256];
    int force = 0;
    int check = 0;

    query_param_value(request->query, "command", command, sizeof(command));
    if (!validate_alarm_command(command)) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_alarm_command\"}\n");
        return;
    }
    if (query_param_value(request->query, "force", force_text, sizeof(force_text))) {
        force = strcmp(force_text, "1") == 0 || strcmp(force_text, "true") == 0;
    }
    if (query_param_value(request->query, "check", check_text, sizeof(check_text))) {
        check = strcmp(check_text, "1") == 0 || strcmp(check_text, "true") == 0;
    }
    if (query_param_value(request->query, "code", code, sizeof(code)) && code[0] != '\0') {
        if (!validate_alarm_code(code)) {
            send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_alarm_code\"}\n");
            return;
        }
        snprintf(
            payload,
            sizeof(payload),
            "{\"type\":\"alarm_command\",\"command\":\"%s\",\"code\":\"%s\"%s%s}",
            command,
            code,
            force ? ",\"force\":true" : "",
            check ? ",\"check\":true" : ""
        );
    } else {
        snprintf(
            payload,
            sizeof(payload),
            "{\"type\":\"alarm_command\",\"command\":\"%s\"%s%s}",
            command,
            force ? ",\"force\":true" : "",
            check ? ",\"check\":true" : ""
        );
    }
    /* Home Assistant answers once the alarm changed its state, or after 5 s that it did not. */
    forward_to_homeassistant_within(client_fd, config, runtime, payload,
        config->home_assistant_request_timeout_ms > ALARM_COMMAND_TIMEOUT_MS
            ? config->home_assistant_request_timeout_ms : ALARM_COMMAND_TIMEOUT_MS);
}

struct http_context {
    struct c300x_config *config;
    struct agent_runtime *runtime;
};

/* The still worker owns a duplicate of this socket: only this descriptor is released, no shutdown. */
static void close_handed_over_client(int fd)
{
    close(fd);
}

static int handle_client(int client_fd, int kind, char *buffer, void *context)
{
    struct http_context *http = context;
    struct c300x_config *config = http->config;
    struct agent_runtime *runtime = http->runtime;
    if (runtime->http_clients.current->deletion) {
        if (!c300x_message_delete_poll(config, runtime)) return 0;
        close_agent_socket(client_fd);
        return 1;
    }
    runtime_set_wake_reason(runtime, kind == LISTENER_UI ? "ui" : "api");
    struct request *request = malloc(sizeof(*request));
    int close_client = 1;

    if (request == NULL) {
        send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"out_of_memory\"}\n");
        c300x_openwebnet_async_abandon(&runtime->openwebnet, client_fd);
        c300x_ringer_release_writer(&runtime->ringer_control, client_fd);
        c300x_video_control_abandon(&runtime->video_control, client_fd);
        close_agent_socket(client_fd);
        return 1;
    }

    if (!parse_request(buffer, request)) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"bad_request\"}\n");
        goto cleanup;
    }
    if (request->body_len > 0 && !c300x_json_object_valid(request->body)) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_json\"}\n");
        goto cleanup;
    }

    if (kind == LISTENER_API) {
        if (!strcmp(request->method,"POST") && !strcmp(request->path,"/api/v1/display/dashboard-touch/check")) {
            if (!api_bearer_authorized(config,request)) send_auth_required(client_fd);
            else close_client=c300x_dashboard_touch_probe(client_fd,request,config);
            goto cleanup;
        }
        if (c300x_http_service_commands_defer(&runtime->maintenance, config, request)) {
            free(request);
            return 0;
        }
        runtime->config_write_waits = 0;
        c300x_openwebnet_async_begin(&runtime->openwebnet, client_fd);
        c300x_video_control_begin(&runtime->video_control, client_fd);
        handle_api_request(client_fd, config, runtime, request);
        {
            /* A request waits for one worker at a time and keeps what the
             * other one holds for it until it is answered. */
            const char *refusal = c300x_openwebnet_async_refusal(&runtime->openwebnet);
            int deferred = refusal == NULL && (c300x_openwebnet_async_deferred(&runtime->openwebnet)
                                               || c300x_video_control_deferred(&runtime->video_control)
                                               || runtime->config_write_waits);

            c300x_openwebnet_async_end(&runtime->openwebnet, deferred);
            c300x_video_control_end(&runtime->video_control, deferred);
            if (deferred || runtime->http_clients.current->deletion) {
                free(request);
                return 0;
            }
            if (refusal != NULL) {
                send_openwebnet_refusal(client_fd, refusal);
            }
        }
        close_client = runtime->ringer_control.client_fd != client_fd
            && runtime->touch_tone.client_fd != client_fd
            && runtime->maintenance.client_fd != client_fd
            && !c300x_http_file_transfers_owns(&runtime->file_transfers, client_fd)
            && runtime->announce.audio_fd != client_fd && !c300x_panel_owns(&runtime->livecam.panel, client_fd);
    } else {
        if (!strcmp(request->path,"/ui/livecam/dashboard-still") && !strcmp(request->method,"GET")) {
            char host[64],local[32];
            snprintf(local,sizeof(local),"127.0.0.1:%u",(unsigned)config->ui_port);
            if (!client_is_loopback(client_fd) || !header_value(request,"host",host,sizeof(host)) || strcmp(local,host))
                send_json(client_fd,403,"Forbidden","{}");
            else if (!runtime->livecam.media.still_port || !c300x_dashboard_still(client_fd,&runtime->livecam.media))
                send_json(client_fd,503,"Service Unavailable","{}");
            else { free(request); close_handed_over_client(client_fd); return 1; }
            goto cleanup;
        }
        close_client = handle_ui_request(client_fd, config, runtime, request)
            && runtime->display_client_fd != client_fd;
    }

cleanup:
    c300x_ringer_release_writer(&runtime->ringer_control, client_fd);
    c300x_openwebnet_async_abandon(&runtime->openwebnet, client_fd);
    c300x_video_control_abandon(&runtime->video_control, client_fd);
    free(request);
    if (close_client) {
        close_agent_socket(client_fd);
    }
    return 1;
}

static int agent_has_home_assistant_connection(
    const struct agent_runtime *runtime,
    int *poll_timeout_ms
)
{
    long long left = c300x_mdns_home_assistant_present_ms(
        runtime->home_assistant_connected_this_run,
        runtime->home_assistant_request_ms,
        c300x_monotonic_ms()
    );

    /* Wake up to announce again once HA has been quiet for too long. */
    if (left > 0) {
        *poll_timeout_ms = min_timeout_ms(*poll_timeout_ms, left < 3600000 ? (int)left : 3600000);
    }
    return left > 0;
}

int c300x_run(struct c300x_config *config)
{
    struct listener listeners[2];
    struct pollfd poll_fds[1 + 2 + 1 + 1 + 1 + 1 + 1 + 1 + 1 + 1 + 1 + 1 + 4 + 2 + 1 + C300X_HTTP_MAX_CLIENTS + C300X_HTTP_MAX_OUTPUTS + C300X_HTTP_MAX_FILE_TRANSFERS + C300X_UI_EVENT_MAX_WAITERS + C300X_RINGER_CONTROL_POLL_FDS + C300X_TOUCH_TONE_POLL_FDS + C300X_DISPLAY_ALERTS_POLL_FDS + C100X_GUI_PRESENCE_POLL_FDS + C100X_ACTIVATION_POLL_FDS + C300X_VIDEO_MAX_POLL_FDS + C300X_LIVECAM_POLL_FDS];
    nfds_t listener_count = 0;
    int udp_fd = -1;
    int memo_led_fd = -1;
    int memo_led_owner = 0;
    int udp_joined = 0;
    struct c300x_mdns mdns;
    struct agent_runtime *runtime = NULL;
    struct c300x_video *video = NULL;
    char video_error[C300X_MAX_ERROR_LEN];
    int ui_listener_enabled = 1;
    int result = 1;

    shutdown_requested = 0;
    int shutdown_fd = c300x_signal_wakeup_init();
    if (shutdown_fd < 0) {
        fprintf(stderr, "fatal: cannot create shutdown wake pipe: %s\n", strerror(errno));
        return 2;
    }
    (void)signal(SIGTERM, handle_shutdown_signal);
    (void)signal(SIGINT, handle_shutdown_signal);

    if (!config->api_no_auth && config->api_token[0] == '\0') {
        fprintf(stderr, "fatal: api_token_missing: api.token must be configured when api.noAuth=false\n");
        return 2;
    }
    runtime = calloc(1, sizeof(*runtime));
    if (runtime == NULL) {
        fprintf(stderr, "fatal: runtime_alloc_failed: failed to allocate agent runtime\n");
        return 2;
    }
    runtime->config = config;
    runtime->floor_bell.fd = -1;
    c300x_call_hub_init(&runtime->calls, config, dispatch_call_event, runtime);
    c300x_call_hub_bind(&runtime->calls, &runtime->video, &runtime->video_control);
    struct http_context http = {.config = config, .runtime = runtime};
    c300x_http_clients_init(&runtime->http_clients);
    runtime->http_clients.config = config;
    c300x_http_file_transfers_init(&runtime->file_transfers);
    runtime->start_monotonic_ms = c300x_monotonic_ms();
    init_audio_codec_running_state(runtime);
    c300x_camera_quality_note_running();
    c300x_ui_events_init(&runtime->ui_events);
    c300x_ringer_control_init(&runtime->ringer_control);
    c300x_touch_tone_init(&runtime->touch_tone, touch_tone_changed, runtime);
    c100x_gui_presence_init(&runtime->c100x_presence);
    c100x_display_init(&runtime->c100x_activation, config);
    c300x_display_alerts_init(&runtime->display_alerts);
    c300x_http_maintenance_init(&runtime->maintenance, maintenance_record_write, runtime);
    c300x_announce_init(&runtime->announce);
    c300x_mic_capture_init(&runtime->mic);
    c300x_livecam_init(&runtime->livecam);
    runtime->livecam.config = config;
    runtime->livecam.panel.emit = emit_display_event, runtime->livecam.panel.emit_context = runtime;
    (void)c300x_openwebnet_async_init(&runtime->openwebnet, &runtime->request_queue);
    (void)c300x_video_control_init(&runtime->video_control, &runtime->request_queue);
    runtime->video_control.shutdown = &shutdown_requested;
    runtime->display_client_fd = -1;
    c300x_mdns_init(&mdns);
    c300x_mqtt_init(&runtime->mqtt);
    voicemail_init(runtime, config);
    memos_init(runtime, config);
    runtime->callbacks = c300x_callback_queue_create();
    if (runtime->callbacks == NULL) {
        fprintf(stderr, "fatal: callback_queue_init_failed\n");
        result = 2;
        goto cleanup;
    }
    if (!c300x_system_metrics_monitor_init(config, &runtime->metrics)) {
        fprintf(stderr, "fatal: system_metrics_instance_id_failed\n");
        result = 2;
        goto cleanup;
    }
    snprintf(mdns.instance_id, sizeof(mdns.instance_id), "%s", runtime->metrics.last.instance_id);
    listeners[listener_count].fd = make_listener(config->listen_host, config->api_port);
    listeners[listener_count].kind = LISTENER_API;
    if (listeners[listener_count].fd < 0) {
        fprintf(
            stderr,
            "fatal: api_bind_failed: failed to bind API listener on %s:%u: %s\n",
            config->listen_host,
            config->api_port,
            strerror(errno)
        );
        result = 2;
        goto cleanup;
    }
    listener_count++;
    /* Only the agent that has the API port: a second start must not end the first one's sound. */
    c300x_announce_take_over(&runtime->announce);
    c300x_mic_capture_take_over(&runtime->mic);
    c300x_livecam_take_over();

    if (ui_listener_enabled) {
        listeners[listener_count].fd = make_listener(C300X_UI_LISTEN_HOST, config->ui_port);
        listeners[listener_count].kind = LISTENER_UI;
        if (listeners[listener_count].fd < 0) {
            fprintf(
                stderr,
                "fatal: ui_bind_failed: failed to bind UI listener on %s:%u: %s\n",
                C300X_UI_LISTEN_HOST,
                config->ui_port,
                strerror(errno)
            );
            result = 2;
            goto cleanup;
        }
        listener_count++;
    }
    udp_fd = create_udp_event_socket(config, &udp_joined);
    /* Without the door entry events a sound could not give way to a call. */
    runtime->announce.door_events = udp_fd >= 0 && udp_joined;
    runtime->mic.door_events = runtime->announce.door_events;
    runtime->livecam.door_events = runtime->announce.door_events;
    if (config->video_enabled) {
        video = c300x_video_create(config, video_error, sizeof(video_error));
        if (video == NULL) {
            fprintf(
                stderr,
                "fatal: video_runtime_start_failed: %s\n",
                video_error[0] != '\0' ? video_error : "video: initialization failed"
            );
            result = 2;
            goto cleanup;
        }
    }
    runtime->video = video;
    if (video != NULL) {
        c300x_video_set_event_callback(video, dispatch_video_event, runtime);
        refresh_smartphone_forwarding_mode(config, runtime);
    }

    /* A failed second start must not adopt or release the running agent's marker. */
    c300x_memo_led_init(&runtime->memo_led, config->memos_text_root, config->memos_voice_root);
    memo_led_owner = 1;
    c300x_floor_bell_open(&runtime->floor_bell);
    if (runtime->memo_led.claim_dir >= 0) memo_led_fd = c300x_memo_led_watch();
    fprintf(stderr, "c300x native agent %s listening api=%s:%u ui=%s\n",
        C300X_NATIVE_AGENT_VERSION,
        config->listen_host,
        config->api_port,
        ui_listener_enabled ? C300X_UI_LISTEN_HOST : "disabled"
    );

    while (!shutdown_requested) {
        sync_ring_receiver_for_forwarding(runtime);
        nfds_t index;
        nfds_t poll_count = listener_count;
        int udp_poll_index = -1;
        int mdns_poll_index = -1;
        int mqtt_poll_index = -1;
        int openwebnet_poll_index = 0;
        int video_control_poll_index = 0;
        int voicemail_poll_index = -1;
        int text_memos_poll_index = -1;
        int voice_memos_poll_index = -1;
        int ui_event_poll_index = -1, ui_event_poll_count = 0;
        int ui_event_poll_slots[C300X_UI_EVENT_MAX_WAITERS];
        int ringer_poll_index, ringer_poll_count;
        int touch_tone_poll_index;
        int c100x_presence_poll_index;
        int display_alerts_poll_index;
        int video_poll_index = -1, video_poll_count = 0;
        int poll_timeout_ms = -1;
        int http_poll_index;
        int output_poll_index;
        int file_poll_index;
        int callback_poll_index;
        int display_poll_index;
        int shutdown_poll_index;
        time_t now = c300x_monotonic_seconds();
        int network_online = runtime_network_online(runtime, now);

        for (index = 0; index < listener_count; index++) {
            poll_fds[index].fd = listeners[index].fd;
            poll_fds[index].events = POLLIN;
            poll_fds[index].revents = 0;
        }
        shutdown_poll_index = (int)poll_count;
        poll_fds[poll_count++] = (struct pollfd){.fd = shutdown_fd, .events = POLLIN};
        int memo_led_index = (int)poll_count;
        poll_fds[poll_count++] = (struct pollfd){.fd = memo_led_fd, .events = POLLIN};
        int floor_index = (int)poll_count;
        poll_fds[poll_count++] = (struct pollfd){.fd = runtime->floor_bell.fd, .events = POLLIN};
        int memo_scan_index = (int)poll_count;
        poll_fds[poll_count++] = (struct pollfd){.fd = c300x_memo_led_pollfd(&runtime->memo_led), .events = POLLIN};
        http_poll_index = (int)poll_count;
        poll_timeout_ms = c300x_http_clients_prepare(
            &runtime->http_clients, &poll_fds[poll_count], c300x_system_metrics_monotonic_ms());
        poll_count += C300X_HTTP_MAX_CLIENTS;
        output_poll_index = (int)poll_count;
        poll_timeout_ms = min_timeout_ms(poll_timeout_ms,
            c300x_http_outputs_prepare(&poll_fds[poll_count]));
        poll_count += C300X_HTTP_MAX_OUTPUTS;
        file_poll_index = (int)poll_count;
        poll_timeout_ms = min_timeout_ms(poll_timeout_ms,
            c300x_http_file_transfers_prepare(&runtime->file_transfers,
                &poll_fds[poll_count], c300x_system_metrics_monotonic_ms()));
        poll_count += C300X_HTTP_MAX_FILE_TRANSFERS;
        poll_timeout_ms = min_timeout_ms(poll_timeout_ms,
            c300x_http_maintenance_prepare(&runtime->maintenance, &poll_fds[poll_count++]));
        poll_timeout_ms = min_timeout_ms(poll_timeout_ms,
            c300x_announce_prepare(&runtime->announce, &poll_fds[poll_count++]));
        poll_timeout_ms = min_timeout_ms(poll_timeout_ms,
            c300x_mic_capture_prepare(&runtime->mic, &poll_fds[poll_count++]));
        int livecam_poll_index = (int)poll_count;
        poll_timeout_ms = min_timeout_ms(poll_timeout_ms,
            c300x_livecam_prepare(&runtime->livecam, &poll_fds[poll_count]));
        poll_count += C300X_LIVECAM_POLL_FDS;
        openwebnet_poll_index = (int)poll_count;
        poll_timeout_ms = min_timeout_ms(poll_timeout_ms,
            c300x_openwebnet_async_prepare(&runtime->openwebnet, &poll_fds[poll_count++]));
        video_control_poll_index = (int)poll_count;
        poll_timeout_ms = min_timeout_ms(poll_timeout_ms,
            c300x_video_control_prepare(&runtime->video_control, &poll_fds[poll_count++]));
        c300x_call_hub_prepare(&runtime->calls, &poll_fds[poll_count++]);
        callback_poll_index = (int)poll_count;
        poll_fds[poll_count++] = (struct pollfd){.fd = c300x_callback_queue_fd(runtime->callbacks), .events = POLLIN};
        display_poll_index = (int)poll_count;
        poll_fds[poll_count++] = (struct pollfd){.fd = c300x_callback_queue_fd(runtime->display_callbacks), .events = POLLIN};
        c300x_mdns_open_if_needed(
            &mdns,
            config,
            agent_has_home_assistant_connection(runtime, &poll_timeout_ms),
            network_online,
            now
        );
        c300x_mqtt_open_if_needed(&runtime->mqtt, config, network_online, now);
        if (udp_fd >= 0) {
            udp_poll_index = (int)poll_count;
            poll_fds[poll_count].fd = udp_fd;
            poll_fds[poll_count].events = POLLIN;
            poll_fds[poll_count].revents = 0;
            poll_count++;
        }
        if (c300x_mdns_fd(&mdns) >= 0) {
            mdns_poll_index = (int)poll_count;
            poll_fds[poll_count].fd = c300x_mdns_fd(&mdns);
            poll_fds[poll_count].events = POLLIN;
            poll_fds[poll_count].revents = 0;
            poll_count++;
        }
        poll_timeout_ms = min_timeout_ms(poll_timeout_ms, c300x_mdns_poll_timeout_ms(&mdns, now));
        if (c300x_mqtt_fd(&runtime->mqtt) >= 0) {
            mqtt_poll_index = (int)poll_count;
            poll_fds[poll_count].fd = c300x_mqtt_fd(&runtime->mqtt);
            poll_fds[poll_count].events = c300x_mqtt_poll_events(&runtime->mqtt);
            poll_fds[poll_count].revents = 0;
            poll_count++;
        }
        poll_timeout_ms = min_timeout_ms(poll_timeout_ms, c300x_mqtt_poll_timeout_ms(&runtime->mqtt, now));
        if (runtime->voicemail.inotify_fd >= 0) {
            voicemail_poll_index = (int)poll_count;
            poll_fds[poll_count].fd = runtime->voicemail.inotify_fd;
            poll_fds[poll_count].events = POLLIN;
            poll_fds[poll_count].revents = 0;
            poll_count++;
        }
        if (runtime->text_memos.inotify_fd >= 0) {
            text_memos_poll_index = (int)poll_count;
            poll_fds[poll_count].fd = runtime->text_memos.inotify_fd;
            poll_fds[poll_count].events = POLLIN;
            poll_fds[poll_count].revents = 0;
            poll_count++;
        }
        if (runtime->voice_memos.inotify_fd >= 0) {
            voice_memos_poll_index = (int)poll_count;
            poll_fds[poll_count].fd = runtime->voice_memos.inotify_fd;
            poll_fds[poll_count].events = POLLIN;
            poll_fds[poll_count].revents = 0;
            poll_count++;
        }
        ui_event_poll_index = (int)poll_count;
        ui_event_poll_count = c300x_ui_events_pollfds(
            &runtime->ui_events,
            &poll_fds[poll_count],
            ui_event_poll_slots,
            (int)((sizeof(poll_fds) / sizeof(poll_fds[0])) - poll_count)
        );
        if (ui_event_poll_count > 0) {
            poll_count += (nfds_t)ui_event_poll_count;
        } else {
            ui_event_poll_index = -1;
        }
        ringer_poll_index = (int)poll_count;
        ringer_poll_count = c300x_ringer_control_pollfds(&runtime->ringer_control, &poll_fds[poll_count]);
        poll_count += (nfds_t)ringer_poll_count;
        poll_timeout_ms = min_timeout_ms(poll_timeout_ms, c300x_ringer_control_timeout_ms(&runtime->ringer_control));
        touch_tone_poll_index = (int)poll_count;
        poll_timeout_ms = min_timeout_ms(poll_timeout_ms,
            c300x_touch_tone_prepare(&runtime->touch_tone, &poll_fds[poll_count]));
        poll_count += C300X_TOUCH_TONE_POLL_FDS;
        c100x_presence_poll_index = (int)poll_count;
        poll_timeout_ms = min_timeout_ms(poll_timeout_ms,
            c100x_gui_presence_prepare(&runtime->c100x_presence, &poll_fds[poll_count++]));
        /* Wakes the loop on the job's output; the step reads it. */
        poll_timeout_ms = min_timeout_ms(poll_timeout_ms,
            c100x_activation_prepare(&runtime->c100x_activation, &poll_fds[poll_count++]));
        display_alerts_poll_index = (int)poll_count;
        (void)c300x_display_alerts_prepare(&runtime->display_alerts, &poll_fds[poll_count]);
        poll_count += C300X_DISPLAY_ALERTS_POLL_FDS;
        if (video != NULL && poll_count < (sizeof(poll_fds) / sizeof(poll_fds[0]))) {
            int max_video_fds = (int)((sizeof(poll_fds) / sizeof(poll_fds[0])) - poll_count);
            video_poll_index = (int)poll_count;
            video_poll_count = c300x_video_pollfds(video, &poll_fds[poll_count], max_video_fds);
            poll_count += (nfds_t)video_poll_count;
            poll_timeout_ms = min_timeout_ms(
                poll_timeout_ms,
                c300x_video_poll_timeout_ms(video)
            );
        }
        if (system_metrics_monitor_active(config)) {
            poll_timeout_ms = min_timeout_ms(
                poll_timeout_ms,
                c300x_system_metrics_monitor_timeout_ms(&runtime->metrics)
            );
        }
        poll_timeout_ms = min_timeout_ms(
            poll_timeout_ms,
            c300x_ui_events_timeout_ms(&runtime->ui_events, now)
        );
        poll_timeout_ms = min_timeout_ms(poll_timeout_ms, c300x_call_hub_timeout_ms(&runtime->calls));
        poll_timeout_ms = min_timeout_ms(poll_timeout_ms, c300x_wifi_power_save_tick(config, c300x_monotonic_ms()));
        runtime->loop_iterations++;
        runtime->last_poll_timeout_ms = poll_timeout_ms;
        runtime->last_poll_count = (int)poll_count;
        int poll_result = poll(poll_fds, poll_count, poll_timeout_ms);
        now = c300x_monotonic_seconds();
        if (shutdown_requested) {
            result = 0;
            break;
        }
        if (poll_result > 0 && poll_fds[shutdown_poll_index].revents) {
            c300x_signal_wakeup_drain();
        }
        if (poll_result < 0) {
            if (errno == EINTR) {
                if (shutdown_requested) {
                    result = 0;
                    break;
                }
                continue;
            }
            fprintf(stderr, "poll failed: %s\n", strerror(errno));
            break;
        }
        if (poll_result == 0) {
            runtime_set_wake_reason(runtime, "timeout");
        } else {
            runtime->poll_wakeups++;
            runtime_set_wake_reason(runtime, "event");
        }
        /* Drain old descriptors before accept can reuse one of their numbers. */
        if (poll_fds[floor_index].revents) {
            unsigned presses = c300x_floor_bell_ready(&runtime->floor_bell, poll_fds[floor_index].revents);
            for (unsigned i = 0; i < presses; i++)
                dispatch_event_internal(config, runtime, "floor_bell.pressed", "{}", 30, 0, 0);
        }
        if (poll_fds[memo_scan_index].revents) c300x_memo_led_ready(&runtime->memo_led);
        if (poll_fds[memo_led_index].revents & POLLIN) {
            drain_inotify_events(memo_led_fd);
            c300x_memo_led_update(&runtime->memo_led, runtime->memo_led.claimed);
        }
        c300x_http_outputs_handle(&poll_fds[output_poll_index]);
        c300x_call_hub_tick(&runtime->calls);
        c300x_http_maintenance_tick(&runtime->maintenance);
        c300x_announce_tick(&runtime->announce);
        c300x_mic_capture_tick(&runtime->mic, runtime->video);
        c300x_livecam_tick(&runtime->livecam, &poll_fds[livecam_poll_index]);
        c300x_panel_audio_tick(&runtime->announce, &runtime->livecam.panel);
        c300x_openwebnet_async_tick(&runtime->openwebnet, &poll_fds[openwebnet_poll_index]);
        c300x_video_control_tick(&runtime->video_control, &poll_fds[video_control_poll_index]);
        c300x_ringer_control_handle_pollfds(&runtime->ringer_control, &poll_fds[ringer_poll_index], ringer_poll_count);
        c300x_ringer_control_expire(&runtime->ringer_control);
        c300x_touch_tone_tick(&runtime->touch_tone, &poll_fds[touch_tone_poll_index]);
        c100x_gui_presence_tick(&runtime->c100x_presence, &poll_fds[c100x_presence_poll_index]);
        {
            const struct c300x_station_activity activity = station_activity(runtime);
            c100x_display_step(&runtime->c100x_activation, config, &activity, &runtime->c100x_presence,
                c300x_run_detached_command);
            c300x_overlay_reboot_step(config, &activity, c300x_run_detached_command);
            c300x_qml_recovery_step(&runtime->maintenance, config, &activity);
        }
        c300x_display_alerts_tick(&runtime->display_alerts, &poll_fds[display_alerts_poll_index]);
        if (poll_fds[callback_poll_index].revents) {
            apply_callback_results(runtime, time(NULL));
        }
        if (poll_fds[display_poll_index].revents) {
            finish_display_callback(runtime);
        }
        c300x_http_file_transfers_handle(&runtime->file_transfers,
            &poll_fds[file_poll_index], c300x_system_metrics_monotonic_ms());
        c300x_http_clients_handle(&runtime->http_clients, &poll_fds[http_poll_index], handle_client, &http);
        for (index = 0; index < listener_count; index++) {
            if ((poll_fds[index].revents & POLLIN) != 0) {
                runtime_set_wake_reason(runtime, listeners[index].kind == LISTENER_UI ? "ui" : "api");
                for (int accepted = 0; accepted < C300X_HTTP_ACCEPT_BUDGET; accepted++) {
                    int client_fd = accept(listeners[index].fd, NULL, NULL);
                    if (client_fd < 0) {
                        if (errno == EINTR) {
                            continue;
                        }
                        if (errno == EAGAIN || errno == EWOULDBLOCK) {
                            break;
                        }
                        break;
                    }
                    runtime->accepted_clients++;
                    set_fd_cloexec(client_fd);
                    if (!c300x_http_clients_add(&runtime->http_clients, client_fd,
                        listeners[index].kind, c300x_system_metrics_monotonic_ms())) {
                        close_agent_socket(client_fd);
                    }
                }
            }
        }
        if (udp_poll_index >= 0 && (poll_fds[udp_poll_index].revents & POLLIN) != 0) {
            runtime_set_wake_reason(runtime, "udp_event");
            handle_udp_event(udp_fd, config, runtime);
        }
        if (mdns_poll_index >= 0) {
            if ((poll_fds[mdns_poll_index].revents & (POLLERR | POLLHUP | POLLNVAL)) != 0) {
                runtime_set_wake_reason(runtime, "mdns_error");
                c300x_mdns_close(&mdns);
            } else if ((poll_fds[mdns_poll_index].revents & POLLIN) != 0) {
                runtime_set_wake_reason(runtime, "mdns");
                c300x_mdns_handle_query(&mdns, config);
            }
        }
        if (mqtt_poll_index >= 0 && poll_fds[mqtt_poll_index].revents) {
            runtime_set_wake_reason(runtime, "mqtt");
            c300x_mqtt_handle_poll(&runtime->mqtt, config, poll_fds[mqtt_poll_index].revents, now);
            handle_mqtt_commands(config, runtime);
        }
        if (voicemail_poll_index >= 0) {
            if ((poll_fds[voicemail_poll_index].revents & (POLLERR | POLLHUP | POLLNVAL)) != 0) {
                runtime_set_wake_reason(runtime, "video_messages_error");
                voicemail_close(&runtime->voicemail);
            } else if ((poll_fds[voicemail_poll_index].revents & POLLIN) != 0) {
                runtime_set_wake_reason(runtime, "video_messages");
                handle_voicemail_inotify(config, runtime);
            }
        }
        if (text_memos_poll_index >= 0) {
            if ((poll_fds[text_memos_poll_index].revents & (POLLERR | POLLHUP | POLLNVAL)) != 0) {
                runtime_set_wake_reason(runtime, "text_memos_error");
                voicemail_close(&runtime->text_memos);
            } else if ((poll_fds[text_memos_poll_index].revents & POLLIN) != 0) {
                runtime_set_wake_reason(runtime, "text_memos");
                handle_memos_inotify(config, runtime, &runtime->text_memos);
            }
        }
        if (voice_memos_poll_index >= 0) {
            if ((poll_fds[voice_memos_poll_index].revents & (POLLERR | POLLHUP | POLLNVAL)) != 0) {
                runtime_set_wake_reason(runtime, "voice_memos_error");
                voicemail_close(&runtime->voice_memos);
            } else if ((poll_fds[voice_memos_poll_index].revents & POLLIN) != 0) {
                runtime_set_wake_reason(runtime, "voice_memos");
                handle_memos_inotify(config, runtime, &runtime->voice_memos);
            }
        }
        if (ui_event_poll_index >= 0) {
            int waiters_before = c300x_ui_events_waiter_count(&runtime->ui_events);
            c300x_ui_events_handle_pollfds(
                &runtime->ui_events,
                &poll_fds[ui_event_poll_index],
                ui_event_poll_slots,
                ui_event_poll_count,
                ui_event_send_json,
                NULL
            );
            if (c300x_ui_events_waiter_count(&runtime->ui_events) < waiters_before) {
                runtime_set_wake_reason(runtime, "ui_event_closed");
            }
        }
        if (video_poll_count > 0 && poll_fds[video_poll_index].revents) {
            runtime_set_wake_reason(runtime, "video");
            c300x_video_handle_pollfds(video, &poll_fds[video_poll_index], video_poll_count);
        }
        c300x_ui_events_expire_waiters(
            &runtime->ui_events,
            now,
            ui_event_send_json,
            NULL
        );
        c300x_mdns_announce_if_due(&mdns, config, now);
        c300x_mqtt_tick(&runtime->mqtt, config, now);
        if (system_metrics_monitor_active(config)) {
            system_metrics_dispatch_if_due(config, runtime, time(NULL));
        }
    }

cleanup:
    c300x_floor_bell_close(&runtime->floor_bell);
    if (memo_led_fd >= 0) close(memo_led_fd);
    if (memo_led_owner) c300x_memo_led_close(&runtime->memo_led);
    if (shutdown_requested && result == 1) {
        result = 0;
    }
    if (runtime != NULL) {
        c300x_command_job_terminate(&runtime->maintenance.job);
        /* Before the API port is free: the next agent finds what this one leaves. */
        c300x_announce_close(&runtime->announce);
        if (runtime->announce.audio_fd >= 0) close_agent_socket(runtime->announce.audio_fd);
        c300x_mic_capture_close(&runtime->mic);
        c300x_livecam_close(&runtime->livecam);
    }
    if (udp_fd >= 0) {
        close(udp_fd);
    }
    c300x_mdns_close(&mdns);
    if (runtime != NULL) {
        c300x_callback_queue_close(runtime->callbacks);
        c300x_callback_queue_close(runtime->display_callbacks);
        if (runtime->display_client_fd >= 0) {
            close_agent_socket(runtime->display_client_fd);
        }
        c300x_http_clients_close(&runtime->http_clients);
        c300x_http_file_transfers_close(&runtime->file_transfers);
        c300x_mqtt_close(&runtime->mqtt);
        voicemail_close(&runtime->voicemail);
        voicemail_close(&runtime->text_memos);
        voicemail_close(&runtime->voice_memos);
        c300x_ui_events_close_all(&runtime->ui_events, ui_event_send_json, NULL);
        c300x_ringer_control_close(&runtime->ringer_control);
        c300x_touch_tone_close(&runtime->touch_tone);
        c100x_gui_presence_close(&runtime->c100x_presence);
        c100x_activation_close(&runtime->c100x_activation);
        c300x_display_alerts_close(&runtime->display_alerts);
        c300x_http_maintenance_close(&runtime->maintenance);
        c300x_openwebnet_async_close(&runtime->openwebnet);
        c300x_call_hub_close(&runtime->calls);
        c300x_video_control_close(&runtime->video_control);
        c300x_hum_learn_close();
        c300x_recent_events_clear(&runtime->recent_events);
        c300x_http_outputs_close();
    }
    c300x_video_destroy(video);
    /* Retain ownership until pending device jobs, including rollback, are closed. */
    for (nfds_t index = 0; index < listener_count; index++) {
        close(listeners[index].fd);
    }
    free(runtime);
    return result;
}
