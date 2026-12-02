#ifdef __arm__
#ifndef _LARGEFILE64_SOURCE
#define _LARGEFILE64_SOURCE 1
#endif
#endif

#include "c300x_agent.h"
#include "device_detect.h"
#include "json_util.h"
#include "string_util.h"
#include "file_stat.h"

#include <ctype.h>
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static void set_error(char *error, size_t error_len, const char *message)
{
    if (error_len == 0) {
        return;
    }
    c300x_copy_string(error, error_len, message);
}

static void safe_copy(char *dest, size_t dest_len, const char *value)
{
    if (dest_len == 0) {
        return;
    }
    c300x_copy_string(dest, dest_len, value);
}

static int address_is_valid(const char *value)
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

static int activation_id_is_valid(const char *value)
{
    size_t len = strlen(value);
    if (len == 0 || len >= C300X_MAX_ACTIVATION_ID_LEN) {
        return 0;
    }
    for (size_t index = 0; index < len; index++) {
        unsigned char ch = (unsigned char)value[index];
        if (!isalnum(ch) && ch != '_' && ch != '-') {
            return 0;
        }
    }
    return 1;
}

static int activation_type_is_valid(const char *value)
{
    return strcmp(value, "lock") == 0
        || strcmp(value, "actuator") == 0
        || strcmp(value, "stair_light") == 0
        || strcmp(value, "generic") == 0
        || strcmp(value, "scenario") == 0
        || strcmp(value, "unknown") == 0;
}

static int activation_address_mode_is_valid(const char *value)
{
    return strcmp(value, "manual") == 0 || strcmp(value, "auto") == 0;
}

static int openwebnet_command_is_valid(const char *value)
{
    size_t len = strlen(value);
    if (len == 0) {
        return 1;
    }
    if (len < 3 || len >= C300X_MAX_FRAME_LEN || value[0] != '*') {
        return 0;
    }
    if (value[len - 1] != '#' || value[len - 2] != '#') {
        return 0;
    }
    for (size_t index = 0; index < len; index++) {
        if (!isdigit((unsigned char)value[index])
            && value[index] != '*'
            && value[index] != '#') {
            return 0;
        }
    }
    return 1;
}

/* One row per key of config.json. The loader reads the rows from first to
 * last, so of several wrong keys the first row's is the one reported. The
 * defaults, the comparison of two configs and the save routine walk the same
 * rows; a key is added here and nowhere else. */
enum field_type {
    FIELD_TEXT,
    FIELD_BOOL,
    FIELD_PORT,          /* 1..65535 */
    FIELD_POSITIVE,      /* 1..60000 */
    FIELD_ZERO,          /* mqtt.qos: the agent publishes with QoS 0 only */
    FIELD_API_TOKEN,     /* the file's token, kept apart from the environment's */
    FIELD_STATION_ID,    /* c300x-<mac>; not written while empty */
    FIELD_BOOL_IF_FALSE, /* written only when false */
    FIELD_OLD_PORT,      /* the former name of the row before it: read when
                          * that one is absent, never written */
    FIELD_ITEMS,         /* activations.items: read, compared and written by hand */
    FIELD_STEP,          /* no key: runs at this place of the load */
};

struct field {
    const char *path;
    uint8_t type;
    uint16_t offset;
    uint16_t size;
    int number;       /* the default of a number or a switch */
    const char *text; /* the default of a text */
    void (*step)(struct c300x_config *config, const char *document, const char *document_end);
};

static void drop_installer_stair_light_address(
    struct c300x_config *config, const char *document, const char *document_end);
static void keep_fixed_camera_resolution(
    struct c300x_config *config, const char *document, const char *document_end);

/* The member's place and size; a member of another C type does not compile. */
#define MEMBER(member, c_type) \
    (uint16_t)(offsetof(struct c300x_config, member) \
        + 0 * sizeof(_Generic(((struct c300x_config *)0)->member, c_type: 0))), \
    (uint16_t)sizeof(((struct c300x_config *)0)->member)
#define TEXT_AS(type, path, member, value) {path, type, MEMBER(member, char *), 0, value, NULL}
#define NUMBER_AS(type, path, member, value) {path, type, MEMBER(member, int), value, NULL, NULL}
#define TEXT(path, member, value) TEXT_AS(FIELD_TEXT, path, member, value)
#define BOOL(path, member, value) NUMBER_AS(FIELD_BOOL, path, member, value)
#define POSITIVE(path, member, value) NUMBER_AS(FIELD_POSITIVE, path, member, value)
#define PORT_AS(type, path, member, value) {path, type, MEMBER(member, uint16_t), value, NULL, NULL}
#define PORT(path, member, value) PORT_AS(FIELD_PORT, path, member, value)
#define STEP(function) {NULL, FIELD_STEP, 0, 0, 0, NULL, function}

static const struct field FIELDS[] = {
    TEXT("listen.host", listen_host, "127.0.0.1"),
    PORT("listen.apiPort", api_port, 8091),
    PORT_AS(FIELD_OLD_PORT, "listen.port", api_port, 0),
    PORT("listen.uiPort", ui_port, 8090),
    BOOL("listen.allowLan", allow_lan, 0),
    TEXT_AS(FIELD_API_TOKEN, "api.token", api_token, ""),
    BOOL("api.noAuth", api_no_auth, 0),
    TEXT_AS(FIELD_STATION_ID, "device.stationId", station_id, ""),
    TEXT("device.model", device_model, "C300X"),
    TEXT("device.firmware", device_firmware, ""),
    /* Empty: the stair light is at the station's own address (conf.xml). */
    TEXT("device.stairLightDefaultAddress", stair_light_default_address, ""),
    TEXT("openwebnet.host", openwebnet_host, "127.0.0.1"),
    PORT("openwebnet.port", openwebnet_port, 20000),
    POSITIVE("openwebnet.timeoutMs", openwebnet_timeout_ms, 3000),
    BOOL("activations.enabled", activations_enabled, 0),
    BOOL("activations.autoDiscover", activations_auto_discover, 1),
    {"activations.items", FIELD_ITEMS, 0, 0, 0, NULL, NULL},
    STEP(drop_installer_stair_light_address),
    POSITIVE("locks.releaseDelayMs", lock_release_delay_ms, 2000),
    BOOL("maintenance.enabled", maintenance_enabled, 0),
    TEXT("maintenance.adminToken", maintenance_admin_token, ""),
    BOOL("maintenance.sshStart.enabled", maintenance_ssh_start_enabled, 0),
    BOOL("maintenance.reboot.enabled", maintenance_reboot_enabled, 0),
    POSITIVE("maintenance.reboot.delayMs", maintenance_reboot_delay_ms, 500),
    BOOL("maintenance.agentRemove.enabled", maintenance_agent_remove_enabled, 0),
    TEXT("maintenance.agentRemove.script", maintenance_agent_remove_script, ""),
    BOOL("maintenance.guiReload.enabled", maintenance_gui_reload_enabled, 0),
    TEXT("maintenance.guiReload.script", maintenance_gui_reload_script, ""),
    BOOL("maintenance.qmlPatch.enabled", maintenance_qml_patch_enabled, 0),
    TEXT("maintenance.qmlPatch.script", maintenance_qml_patch_script, ""),
    BOOL("maintenance.firewall.enabled", maintenance_firewall_enabled, 0),
    TEXT("maintenance.firewall.path", maintenance_firewall_path, "/etc/network/if-pre-up.d/iptables"),
    TEXT("maintenance.firewall.backupPath", maintenance_firewall_backup_path,
        "/home/bticino/cfg/extra/c300x-device-file-backups/original/etc/network/if-pre-up.d/iptables"),
    BOOL("maintenance.ipv6Firewall.enabled", maintenance_ipv6_firewall_enabled, 0),
    TEXT("maintenance.ipv6Firewall.path", maintenance_ipv6_firewall_path, "/etc/network/if-pre-up.d/iptables6"),
    TEXT("maintenance.ipv6Firewall.backupPath", maintenance_ipv6_firewall_backup_path,
        "/home/bticino/cfg/extra/c300x-device-file-backups/original/etc/network/if-pre-up.d/iptables6"),
    BOOL("maintenance.allowNoAuth", maintenance_no_auth_allowed, 0),
    BOOL("mdns.enabled", mdns_enabled, 1),
    TEXT("mdns.name", mdns_name, "BTicino C300X"),
    BOOL("callbacks.httpsEnabled", https_callbacks_enabled, 0),
    POSITIVE("events.callbackTimeoutMs", callback_timeout_ms, 2500),
    BOOL("events.udp.enabled", events_enabled, 1),
    TEXT("events.udp.group", events_group, "239.255.76.67"),
    PORT("events.udp.port", events_port, 7667),
    BOOL("mqtt.enabled", mqtt_enabled, 0),
    TEXT("mqtt.host", mqtt_host, ""),
    PORT("mqtt.port", mqtt_port, 1883),
    TEXT("mqtt.username", mqtt_username, ""),
    TEXT("mqtt.password", mqtt_password, ""),
    TEXT("mqtt.clientId", mqtt_client_id, "c300x-native-agent"),
    TEXT("mqtt.commandHost", mqtt_command_host, "127.0.0.1"),
    PORT("mqtt.commandPort", mqtt_command_port, 30006),
    TEXT("mqtt.topics.command", mqtt_command_topic, "Bticino/rx"),
    TEXT("mqtt.topics.event", mqtt_event_topic, "Bticino/tx"),
    TEXT("mqtt.topics.jsonEvent", mqtt_json_event_topic, ""),
    TEXT("mqtt.topics.status", mqtt_status_topic, "Bticino/start_date"),
    TEXT("mqtt.topics.availability", mqtt_availability_topic, "Bticino/LastWillT"),
    NUMBER_AS(FIELD_ZERO, "mqtt.qos", mqtt_qos, 0),
    POSITIVE("mqtt.keepaliveSeconds", mqtt_keepalive_seconds, 120),
    POSITIVE("mqtt.reconnectInitialSeconds", mqtt_reconnect_initial_seconds, 30),
    POSITIVE("mqtt.reconnectMaxSeconds", mqtt_reconnect_max_seconds, 600),
    BOOL("answeringMachine.messages.enabled", answering_machine_messages_enabled, 1),
    TEXT("answeringMachine.messages.root", answering_machine_messages_root, "/home/bticino/cfg/extra/47/messages"),
    BOOL("answeringMachine.messages.watch", answering_machine_messages_watch, 1),
    POSITIVE("answeringMachine.messages.maxMessages", answering_machine_messages_max, 64),
    BOOL("systemMetrics.enabled", system_metrics_enabled, 1),
    BOOL("systemMetrics.watch", system_metrics_watch, 1),
    POSITIVE("systemMetrics.sampleIntervalSeconds", system_metrics_sample_interval_seconds, 30),
    POSITIVE("systemMetrics.heartbeatSeconds", system_metrics_heartbeat_seconds, 600),
    POSITIVE("systemMetrics.changePercent", system_metrics_change_percent, 5),
    BOOL("memos.enabled", memos_enabled, 1),
    TEXT("memos.textRoot", memos_text_root, "/home/bticino/cfg/extra/47/memos_text"),
    TEXT("memos.voiceRoot", memos_voice_root, "/home/bticino/cfg/extra/47/memos_voice"),
    TEXT("memos.recordsDir", memos_records_dir, "/var/tmp/records"),
    BOOL("memos.watch", memos_watch, 1),
    POSITIVE("memos.maxMemos", memos_max, 64),
    TEXT("locks.items.default.name", lock_name, "Main door"),
    TEXT("locks.items.default.address", lock_address, "20"),
    BOOL("displayBridge.enabled", display_bridge_enabled, 0),
    BOOL("displayBridge.feedbackEnabled", display_feedback_enabled, 1),
    BOOL("wifi.powerSave", wifi_power_save, 1),
    POSITIVE("displayBridge.homeAssistant.requestTimeoutMs", home_assistant_request_timeout_ms, 3000),
    BOOL("video.enabled", video_enabled, 0),
    BOOL("video.av.highResolution", video_av_high_resolution, 1),
    NUMBER_AS(FIELD_BOOL_IF_FALSE, "video.av.ringHighResolution", video_av_ring_high_resolution, 1),
    STEP(keep_fixed_camera_resolution),
    PORT("video.rtsp.port", video_rtsp_port, 6554),
    PORT("video.rtsp.rtpPortStart", video_rtp_port_start, 10000),
    TEXT("video.rtsp.path", video_rtsp_path, "/doorbell"),
    TEXT("video.rtsp.videoPath", video_rtsp_video_path, "/doorbell-video"),
    TEXT("video.rtsp.recorderPath", video_rtsp_recorder_path, "/doorbell-recorder"),
    TEXT("video.rtsp.username", video_rtsp_username, ""),
    TEXT("video.rtsp.password", video_rtsp_password, ""),
    TEXT("video.sip.domain", video_sip_domain, ""),
    TEXT("video.sip.devaddr", video_sip_devaddr, "20"),
    TEXT("video.sip.localIp", video_sip_local_ip, "127.0.0.1"),
    PORT("video.sip.localPort", video_sip_local_port, 5060),
    BOOL("video.sip.useTcp", video_sip_use_tcp, 1),
};
#define FIELDS_END (FIELDS + sizeof(FIELDS) / sizeof(FIELDS[0]))

/* The file's layout is older than the table and stays as it is: the keys in
 * this order (a name stands for every row below it, in the table's order) and
 * these objects on one line. */
static const char *const SAVE_ORDER[] = {
    "listen", "api", "device", "openwebnet", "activations", "locks", "maintenance", "mdns", "callbacks",
    "events", "mqtt", "answeringMachine", "memos", "systemMetrics", "video.enabled", "video.av", "video.sip",
    "video.rtsp.port", "video.rtsp.path", "video.rtsp.videoPath", "video.rtsp.recorderPath",
    "video.rtsp.username", "video.rtsp.password", "video.rtsp.rtpPortStart", "wifi", "displayBridge",
};
static const char *const ONE_LINE_OBJECTS[] = {
    "maintenance.sshStart", "maintenance.reboot", "maintenance.agentRemove", "maintenance.guiReload",
    "maintenance.qmlPatch", "maintenance.firewall", "maintenance.ipv6Firewall", "mdns", "callbacks",
    "events.udp", "mqtt.topics", "answeringMachine.messages", "systemMetrics", "video.av", "video.sip",
    "video.rtsp", "wifi", "displayBridge.homeAssistant",
};

/* The row's member. The comparison and the save routine only read through it. */
static char *field_text(const struct c300x_config *config, const struct field *field)
{
    return (char *)(uintptr_t)config + field->offset;
}

static int *field_number(const struct c300x_config *config, const struct field *field)
{
    return (int *)(void *)field_text(config, field);
}

static uint16_t *field_port(const struct c300x_config *config, const struct field *field)
{
    return (uint16_t *)(void *)field_text(config, field);
}

void c300x_default_config(struct c300x_config *config)
{
    memset(config, 0, sizeof(*config));
    safe_copy(config->config_path, sizeof(config->config_path), "config.json");
    safe_copy(config->lock_id, sizeof(config->lock_id), "default");
    for (const struct field *field = FIELDS; field < FIELDS_END; field++) {
        switch (field->type) {
        case FIELD_OLD_PORT:
        case FIELD_ITEMS:
        case FIELD_STEP:
            break;
        case FIELD_PORT:
            *field_port(config, field) = (uint16_t)field->number;
            break;
        case FIELD_BOOL:
        case FIELD_BOOL_IF_FALSE:
        case FIELD_POSITIVE:
        case FIELD_ZERO:
            *field_number(config, field) = field->number;
            break;
        default:
            safe_copy(field_text(config, field), field->size, field->text);
            break;
        }
    }
}

static char *read_file(const char *path, char *error, size_t error_len)
{
    FILE *file = fopen(path, "rb");
    long size;
    char *buffer;

    if (file == NULL) {
        snprintf(error, error_len, "cannot open config: %s", strerror(errno));
        return NULL;
    }
    if (fseek(file, 0, SEEK_END) != 0) {
        set_error(error, error_len, "cannot seek config");
        fclose(file);
        return NULL;
    }
    size = ftell(file);
    if (size < 0 || size > 1024 * 1024) {
        set_error(error, error_len, "invalid config size");
        fclose(file);
        return NULL;
    }
    if (fseek(file, 0, SEEK_SET) != 0) {
        set_error(error, error_len, "cannot rewind config");
        fclose(file);
        return NULL;
    }
    buffer = calloc((size_t)size + 1, 1);
    if (buffer == NULL) {
        set_error(error, error_len, "out of memory");
        fclose(file);
        return NULL;
    }
    if (fread(buffer, 1, (size_t)size, file) != (size_t)size) {
        set_error(error, error_len, "cannot read config");
        free(buffer);
        fclose(file);
        return NULL;
    }
    if (memchr(buffer, '\0', (size_t)size) != NULL) {
        set_error(error, error_len, "config contains an embedded NUL");
        free(buffer);
        fclose(file);
        return NULL;
    }
    fclose(file);
    return buffer;
}

static const char *skip_ws(const char *ptr, const char *end)
{
    while (ptr < end && isspace((unsigned char)*ptr)) {
        ptr++;
    }
    return ptr;
}

static const char *skip_json_value(const char *ptr, const char *end)
{
    return c300x_json_skip_value(ptr, end);
}

static int find_member(
    const char *object_start,
    const char *object_end,
    const char *key,
    const char **value
)
{
    return c300x_json_find_member(object_start, object_end, key, value);
}

static int object_bounds(const char *value, const char *document_end, const char **end)
{
    const char *after;

    value = skip_ws(value, document_end);
    if (value >= document_end || *value != '{') {
        return 0;
    }
    after = skip_json_value(value, document_end);
    if (after == NULL) {
        return 0;
    }
    *end = after;
    return 1;
}

static int array_bounds(const char *value, const char *document_end, const char **end)
{
    const char *after;

    value = skip_ws(value, document_end);
    if (value >= document_end || *value != '[') {
        return 0;
    }
    after = skip_json_value(value, document_end);
    if (after == NULL) {
        return 0;
    }
    *end = after;
    return 1;
}

static int string_value(const char *value, const char *document_end, char *out, size_t out_len)
{
    return c300x_json_decode_string(skip_ws(value, document_end), document_end,
        out, out_len, NULL);
}

static int uint16_value(const char *value, const char *document_end, uint16_t *out)
{
    char *parse_end = NULL;
    long parsed;

    value = skip_ws(value, document_end);
    parsed = strtol(value, &parse_end, 10);
    if (parse_end == value || parsed <= 0 || parsed > 65535) {
        return 0;
    }
    *out = (uint16_t)parsed;
    return 1;
}

static int int_value(const char *value, const char *document_end, int *out)
{
    char *parse_end = NULL;
    long parsed;

    value = skip_ws(value, document_end);
    parsed = strtol(value, &parse_end, 10);
    if (parse_end == value || parsed <= 0 || parsed > 60000) {
        return 0;
    }
    *out = (int)parsed;
    return 1;
}

static int int_range_value(
    const char *value,
    const char *document_end,
    int minimum,
    int maximum,
    int *out
)
{
    char *parse_end = NULL;
    long parsed;

    value = skip_ws(value, document_end);
    parsed = strtol(value, &parse_end, 10);
    if (parse_end == value || parsed < minimum || parsed > maximum) {
        return 0;
    }
    *out = (int)parsed;
    return 1;
}

static int bool_value(const char *value, const char *document_end, int *out)
{
    value = skip_ws(value, document_end);
    if ((size_t)(document_end - value) >= 4 && strncmp(value, "true", 4) == 0) {
        *out = 1;
        return 1;
    }
    if ((size_t)(document_end - value) >= 5 && strncmp(value, "false", 5) == 0) {
        *out = 0;
        return 1;
    }
    return 0;
}

static const char *next_array_value(
    const char *ptr,
    const char *array_end,
    const char **value,
    const char **value_end
)
{
    const char *after;

    ptr = skip_ws(ptr, array_end);
    if (ptr >= array_end || *ptr == ']') {
        return NULL;
    }
    after = skip_json_value(ptr, array_end);
    if (after == NULL || after <= ptr) {
        return NULL;
    }
    *value = ptr;
    *value_end = after;
    after = skip_ws(after, array_end);
    if (after < array_end && *after == ',') {
        after++;
    } else if (after < array_end && *after != ']') {
        return NULL;
    }
    return after;
}

enum { ACTIVATION_ITEM_INVALID = 0, ACTIVATION_ITEM_KEPT = 1, ACTIVATION_ITEM_LEFT_OUT = 2 };

/* migrated is passed for the agent's own configuration file only: its items
 * of the gone type "light" are left out and *migrated is set. A request's
 * "light" is an invalid type. */
static int parse_activation_item(
    const char *item,
    const char *document_end,
    struct c300x_activation *activation,
    int *migrated,
    char *error,
    size_t error_len
)
{
    const char *item_end;
    const char *value;
    char activation_id[C300X_MAX_ACTIVATION_ID_LEN + 1];

    memset(activation, 0, sizeof(*activation));
    safe_copy(activation->type, sizeof(activation->type), "unknown");
    safe_copy(activation->address_mode, sizeof(activation->address_mode), "manual");
    if (!object_bounds(item, document_end, &item_end)) {
        set_error(error, error_len, "activations.items entries must be objects");
        return 0;
    }
    if (!find_member(item, item_end, "id", &value)
        || !string_value(value, document_end, activation_id, sizeof(activation_id))
        || !activation_id_is_valid(activation_id)) {
        set_error(error, error_len, "activations item id must be a safe string");
        return 0;
    }
    safe_copy(activation->id, sizeof(activation->id), activation_id);
    if (!find_member(item, item_end, "name", &value)
        || !string_value(value, document_end, activation->name, sizeof(activation->name))
        || activation->name[0] == '\0') {
        set_error(error, error_len, "activations item name must be a string");
        return 0;
    }
    if (find_member(item, item_end, "type", &value)) {
        int read = string_value(value, document_end, activation->type, sizeof(activation->type));
        if (read && migrated != NULL && strcmp(activation->type, "light") == 0) {
            memset(activation, 0, sizeof(*activation));
            *migrated = 1;
            return ACTIVATION_ITEM_LEFT_OUT;
        }
        if (!read || !activation_type_is_valid(activation->type)) {
            set_error(error, error_len, "activations item type is invalid");
            return 0;
        }
    }
    if (find_member(item, item_end, "addressMode", &value)) {
        if (!string_value(value, document_end, activation->address_mode, sizeof(activation->address_mode))
            || !activation_address_mode_is_valid(activation->address_mode)) {
            set_error(error, error_len, "activations item addressMode is invalid");
            return 0;
        }
    }
    if (find_member(item, item_end, "address", &value)) {
        if (!string_value(value, document_end, activation->address, sizeof(activation->address))
            || !address_is_valid(activation->address)) {
            set_error(error, error_len, "activations item address is invalid");
            return 0;
        }
    }
    if (find_member(item, item_end, "pressCommand", &value)) {
        if (!string_value(value, document_end, activation->press_command, sizeof(activation->press_command))
            || !openwebnet_command_is_valid(activation->press_command)) {
            set_error(error, error_len, "activations item pressCommand is invalid");
            return 0;
        }
    }
    if (find_member(item, item_end, "releaseCommand", &value)) {
        if (!string_value(value, document_end, activation->release_command, sizeof(activation->release_command))
            || !openwebnet_command_is_valid(activation->release_command)) {
            set_error(error, error_len, "activations item releaseCommand is invalid");
            return 0;
        }
    }
    if (find_member(item, item_end, "holdMs", &value)
        && !int_range_value(value, document_end, 0, 60000, &activation->hold_ms)) {
        set_error(error, error_len, "activations item holdMs is invalid");
        return 0;
    }
    return ACTIVATION_ITEM_KEPT;
}

static int parse_activation_items_value(
    const char *value,
    const char *document_end,
    struct c300x_config *config,
    int stored,
    char *error,
    size_t error_len
)
{
    const char *array_end;
    const char *ptr;
    const char *item;
    const char *item_end;

    if (!array_bounds(value, document_end, &array_end)) {
        set_error(error, error_len, "activations.items must be an array");
        return 0;
    }
    config->activations_count = 0;
    ptr = skip_ws(value, array_end);
    if (ptr < array_end && *ptr == '[') {
        ptr++;
    }
    while ((ptr = next_array_value(ptr, array_end, &item, &item_end)) != NULL) {
        (void)item_end;
        if (config->activations_count >= C300X_MAX_ACTIVATIONS) {
            set_error(error, error_len, "too many activations configured");
            return 0;
        }
        int parsed = parse_activation_item(
            item,
            document_end,
            &config->activations[config->activations_count],
            stored ? &config->config_migrated : NULL,
            error,
            error_len
        );
        if (parsed == ACTIVATION_ITEM_INVALID) {
            return 0;
        }
        if (parsed == ACTIVATION_ITEM_KEPT) {
            config->activations_count++;
        }
    }
    return 1;
}

/* Rules over the whole activation list. The loader and the API setter share
 * them, so the API cannot save a list the next agent start would refuse. */
static int activation_items_valid(const struct c300x_config *config, char *error, size_t error_len)
{
    for (int index = 0; index < config->activations_count; index++) {
        const struct c300x_activation *activation = &config->activations[index];
        int has_command = activation->press_command[0] != '\0';
        int has_address = activation->address[0] != '\0';
        int auto_address = strcmp(activation->address_mode, "auto") == 0;

        for (int other = index + 1; other < config->activations_count; other++) {
            if (strcmp(activation->id, config->activations[other].id) == 0) {
                set_error(error, error_len, "activations item ids must be unique");
                return 0;
            }
        }
        if (strcmp(activation->type, "unknown") == 0) {
            continue;
        }
        if (strcmp(activation->type, "lock") == 0 && !has_address && !has_command && !auto_address) {
            set_error(error, error_len, "lock activations need address, addressMode=auto or pressCommand");
            return 0;
        }
        if ((strcmp(activation->type, "actuator") == 0 || strcmp(activation->type, "stair_light") == 0)
            && !has_address
            && !has_command
            && !auto_address) {
            set_error(error, error_len, "actuator and stair_light activations need address, addressMode=auto or pressCommand");
            return 0;
        }
        if ((strcmp(activation->type, "generic") == 0 || strcmp(activation->type, "scenario") == 0)
            && !has_command
            && !auto_address) {
            set_error(error, error_len, "generic activations need addressMode=auto or pressCommand");
            return 0;
        }
    }
    return 1;
}

int c300x_config_set_activation_items_json(
    struct c300x_config *config,
    const char *items_json,
    char *error,
    size_t error_len
)
{
    const char *document_end;

    if (items_json == NULL) {
        set_error(error, error_len, "activations.items must be an array");
        return 0;
    }
    document_end = items_json + strlen(items_json);
    const char *after = c300x_json_skip_value(items_json, document_end);
    if (after == NULL || skip_ws(after, document_end) != document_end) {
        set_error(error, error_len, "activations.items must be a valid JSON array");
        return 0;
    }
    if (!parse_activation_items_value(
        items_json,
        document_end,
        config,
        0,
        error,
        error_len
    )) {
        return 0;
    }
    return activation_items_valid(config, error, error_len);
}

int c300x_config_listen_valid(const struct c300x_config *config, char *error, size_t error_len) {
    /* The listener treats a host with a colon as IPv6 and anything else as
     * IPv4, so the same split decides what a valid literal is here. */
    struct in6_addr address6;
    struct in_addr address;
    int is_ipv6 = strchr(config->listen_host, ':') != NULL;
    if (is_ipv6
            ? inet_pton(AF_INET6, config->listen_host, &address6) != 1
            : inet_pton(AF_INET, config->listen_host, &address) != 1) {
        set_error(error, error_len, "listen.host must be an IPv4 or IPv6 address");
        return 0;
    }
    if (config->api_port == 0 || config->ui_port == 0 || config->api_port == config->ui_port) {
        set_error(error, error_len, "listen.apiPort and listen.uiPort must be different, non-zero ports");
        return 0;
    }
    if (
        config->video_enabled
        && (config->api_port == config->video_rtsp_port || config->ui_port == config->video_rtsp_port)
    ) {
        set_error(error, error_len, "listen ports must differ from video.rtsp.port");
        return 0;
    }
    return 1;
}

/* The Qt 5 display of C300X firmware 3.0.x: its pages are built into the
 * display program and changed through the agent's resource overlay. The
 * C100X has the Qt 5 library too, but its own pages and no overlay. */
int c300x_device_display_is_qt5(void)
{
    return c300x_device_display_kind() == C300X_DISPLAY_QT5_RCC;
}

/* The value at "object.object.key"; 0 when a part is absent or no object. */
static int member_at(const char *document, const char *document_end, const char *path, const char **value)
{
    const char *object = document;
    const char *object_end = document_end;

    for (;;) {
        char key[32];
        size_t len = strcspn(path, ".");

        if (len >= sizeof(key)) {
            return 0;
        }
        memcpy(key, path, len);
        key[len] = '\0';
        if (!find_member(object, object_end, key, value)) {
            return 0;
        }
        if (path[len] == '\0') {
            return 1;
        }
        object = *value;
        if (!object_bounds(object, document_end, &object_end)) {
            return 0;
        }
        path += len + 1;
    }
}

/* Before 3.1 the installer always wrote the stair-light address "10",
 * never the user's choice, and every saved file had
 * activations.discoveryRoots, which 3.1 no longer writes. In such a file
 * "10" gives way to the station's own address (conf.xml); a "10" set
 * since then stays. */
static void drop_installer_stair_light_address(
    struct c300x_config *config, const char *document, const char *document_end)
{
    const char *value;

    if (member_at(document, document_end, "activations.discoveryRoots", &value)
        && strcmp(config->stair_light_default_address, "10") == 0) {
        config->stair_light_default_address[0] = '\0';
        config->config_migrated = 1;
    }
}

/* C300X 3.0.x and the C100X: bt_av_media only fans out the low-res
 * video branch (multiudp_low_res); the high-res branch (#0) has no
 * multiudpsink there, so its stream never reaches the agent. Low-res
 * is fixed, whatever the config says. */
static void keep_fixed_camera_resolution(
    struct c300x_config *config, const char *document, const char *document_end)
{
    (void)document;
    (void)document_end;
    if (c300x_device_camera_resolution_fixed()) {
        config->video_av_high_resolution = 0;
    }
}

/* Reads one key into its member; a refused value names the key and what it
 * has to be. */
static int read_field(
    const struct field *field,
    const char *value,
    const char *document_end,
    struct c300x_config *config,
    char *error,
    size_t error_len
)
{
    static const char *const must_be[] = {
        [FIELD_TEXT] = "a string",
        [FIELD_BOOL] = "a boolean",
        [FIELD_PORT] = "a valid port",
        [FIELD_POSITIVE] = "positive",
        [FIELD_ZERO] = "0",
        [FIELD_API_TOKEN] = "a string",
        [FIELD_STATION_ID] = "c300x- followed by a lowercase MAC",
        [FIELD_BOOL_IF_FALSE] = "a boolean",
        [FIELD_OLD_PORT] = "a valid port",
    };
    char message[128];
    int ok;

    switch (field->type) {
    case FIELD_ITEMS:
        return parse_activation_items_value(value, document_end, config, 1, error, error_len);
    case FIELD_BOOL:
    case FIELD_BOOL_IF_FALSE:
        ok = bool_value(value, document_end, field_number(config, field));
        break;
    case FIELD_PORT:
    case FIELD_OLD_PORT:
        ok = uint16_value(value, document_end, field_port(config, field));
        break;
    case FIELD_POSITIVE:
        ok = int_value(value, document_end, field_number(config, field));
        break;
    case FIELD_ZERO:
        ok = int_range_value(value, document_end, 0, 0, field_number(config, field));
        break;
    default:
        ok = string_value(value, document_end, field_text(config, field), field->size);
        if (ok && field->type == FIELD_API_TOKEN) {
            safe_copy(config->api_file_token, sizeof(config->api_file_token), config->api_token);
        }
        if (field->type == FIELD_STATION_ID) {
            ok = ok && strncmp(config->station_id, "c300x-", 6) == 0
                && strspn(config->station_id + 6, "0123456789abcdef") == 12;
        }
        break;
    }
    if (!ok) {
        snprintf(message, sizeof(message), "%s must be %s", field->path, must_be[field->type]);
        set_error(error, error_len, message);
    }
    return ok;
}

int c300x_load_config(
    const char *config_path,
    struct c300x_config *config,
    char *error,
    size_t error_len
)
{
    const char *env_token;
    char *document = NULL;
    const char *document_end;
    const char *value;
    int found = 0;

    c300x_default_config(config);
    env_token = getenv("C300X_AGENT_TOKEN");
    if (config_path != NULL && config_path[0] != '\0') {
        safe_copy(config->config_path, sizeof(config->config_path), config_path);
    }

    if (config_path == NULL || config_path[0] == '\0') {
        if (env_token != NULL && env_token[0] != '\0') {
            safe_copy(config->api_token, sizeof(config->api_token), env_token);
            config->api_token_from_env = 1;
        }
        return 1;
    }

    document = read_file(config_path, error, error_len);
    if (document == NULL) {
        return 0;
    }
    document_end = document + strlen(document);
    if (!c300x_json_object_valid(document)) {
        free(document);
        set_error(error, error_len, "config must be a valid JSON object");
        return 0;
    }

    for (const struct field *field = FIELDS; field < FIELDS_END; field++) {
        if (field->type == FIELD_STEP) {
            field->step(config, document, document_end);
            continue;
        }
        if (field->type == FIELD_OLD_PORT && found) {
            continue;
        }
        found = member_at(document, document_end, field->path, &value);
        if (found && !read_field(field, value, document_end, config, error, error_len)) {
            free(document);
            return 0;
        }
    }
    free(document);
    if (env_token != NULL && env_token[0] != '\0') {
        safe_copy(config->api_token, sizeof(config->api_token), env_token);
        config->api_token_from_env = 1;
    }

    if (strcmp(config->listen_host, "127.0.0.1") != 0 && !config->allow_lan) {
        set_error(error, error_len, "LAN binding requires listen.allowLan=true");
        return 0;
    }
    if (!c300x_config_listen_valid(config, error, error_len)) {
        return 0;
    }
    if (config->stair_light_default_address[0] != '\0' && !address_is_valid(config->stair_light_default_address)) {
        set_error(error, error_len, "invalid default stair-light address");
        return 0;
    }
    if (!address_is_valid(config->lock_address)) {
        set_error(error, error_len, "invalid default lock address");
        return 0;
    }
    if (!config->api_no_auth && config->api_token[0] == '\0') {
        set_error(error, error_len, "api.token must be configured when api.noAuth=false");
        return 0;
    }
    if (
        config->maintenance_enabled
        && (
            config->maintenance_ssh_start_enabled
            || config->maintenance_reboot_enabled
            || config->maintenance_agent_remove_enabled
            || config->maintenance_gui_reload_enabled
            || config->maintenance_qml_patch_enabled
            || config->maintenance_firewall_enabled
            || config->maintenance_ipv6_firewall_enabled
        )
        && config->maintenance_admin_token[0] == '\0'
        && !(config->api_no_auth && config->maintenance_no_auth_allowed)
    ) {
        set_error(error, error_len, "maintenance.adminToken must be set when maintenance actions are enabled");
        return 0;
    }
    if (!c300x_device_display_files_patchable()) {
        /* No display files the Display patch can edit: there is no patch to
         * offer, so its maintenance actions are not advertised either. */
        config->maintenance_qml_patch_enabled = 0;
    }
    if (!c300x_device_display_restartable()) {
        config->maintenance_gui_reload_enabled = 0;
    }
    if (config->maintenance_qml_patch_enabled && config->maintenance_qml_patch_script[0] == '\0') {
        set_error(error, error_len, "maintenance.qmlPatch.script must be set when enabled");
        return 0;
    }
    if (config->maintenance_agent_remove_enabled && config->maintenance_agent_remove_script[0] == '\0') {
        set_error(error, error_len, "maintenance.agentRemove.script must be set when enabled");
        return 0;
    }
    if (config->maintenance_gui_reload_enabled && config->maintenance_gui_reload_script[0] == '\0') {
        set_error(error, error_len, "maintenance.guiReload.script must be set when enabled");
        return 0;
    }
    if (config->maintenance_firewall_enabled) {
        if (
            config->maintenance_firewall_path[0] == '\0'
            || config->maintenance_firewall_backup_path[0] == '\0'
        ) {
            set_error(error, error_len, "maintenance.firewall paths must be set when enabled");
            return 0;
        }
        if (
            config->maintenance_firewall_path[0] != '/'
            || config->maintenance_firewall_backup_path[0] != '/'
        ) {
            set_error(error, error_len, "maintenance.firewall paths must be absolute");
            return 0;
        }
    }
    if (config->maintenance_ipv6_firewall_enabled) {
        if (
            config->maintenance_ipv6_firewall_path[0] == '\0'
            || config->maintenance_ipv6_firewall_backup_path[0] == '\0'
        ) {
            set_error(error, error_len, "maintenance.ipv6Firewall paths must be set when enabled");
            return 0;
        }
        if (
            config->maintenance_ipv6_firewall_path[0] != '/'
            || config->maintenance_ipv6_firewall_backup_path[0] != '/'
        ) {
            set_error(error, error_len, "maintenance.ipv6Firewall paths must be absolute");
            return 0;
        }
    }
    if (config->mqtt_enabled) {
        if (config->mqtt_host[0] == '\0') {
            set_error(error, error_len, "mqtt.host must be set when mqtt.enabled=true");
            return 0;
        }
        if (config->mqtt_client_id[0] == '\0') {
            set_error(error, error_len, "mqtt.clientId must be set when mqtt.enabled=true");
            return 0;
        }
        if (config->mqtt_command_topic[0] != '\0' && config->mqtt_command_host[0] == '\0') {
            set_error(error, error_len, "mqtt.commandHost must be set when command topic is enabled");
            return 0;
        }
        if (config->mqtt_command_topic[0] == '\0' && config->mqtt_event_topic[0] == '\0') {
            set_error(error, error_len, "at least one MQTT command or event topic must be set");
            return 0;
        }
    }
    if (config->mqtt_qos != 0) {
        set_error(error, error_len, "mqtt.qos must be 0");
        return 0;
    }
    if (config->mqtt_keepalive_seconds < 10) {
        set_error(error, error_len, "mqtt.keepaliveSeconds must be >= 10");
        return 0;
    }
    if (config->mqtt_reconnect_initial_seconds < 1) {
        set_error(error, error_len, "mqtt.reconnectInitialSeconds must be >= 1");
        return 0;
    }
    if (config->mqtt_reconnect_max_seconds < config->mqtt_reconnect_initial_seconds) {
        set_error(error, error_len, "mqtt.reconnectMaxSeconds must be >= reconnectInitialSeconds");
        return 0;
    }
    if (config->activations_count < 0 || config->activations_count > C300X_MAX_ACTIVATIONS) {
        set_error(error, error_len, "activations.items exceeds native limit");
        return 0;
    }
    if (!activation_items_valid(config, error, error_len)) {
        return 0;
    }
    if (config->video_rtsp_path[0] == '\0' || config->video_rtsp_video_path[0] == '\0') {
        set_error(error, error_len, "video.rtsp.path and video.rtsp.videoPath must be set");
        return 0;
    }
    if (
        config->answering_machine_messages_enabled
        && config->answering_machine_messages_root[0] == '\0'
    ) {
        set_error(error, error_len, "answeringMachine.messages.root must be set when enabled");
        return 0;
    }
    if (config->answering_machine_messages_max > C300X_MAX_VOICEMAIL_MESSAGES) {
        set_error(error, error_len, "answeringMachine.messages.maxMessages exceeds native limit");
        return 0;
    }
    if (config->system_metrics_sample_interval_seconds < 5) {
        set_error(error, error_len, "systemMetrics.sampleIntervalSeconds must be >= 5");
        return 0;
    }
    if (config->system_metrics_heartbeat_seconds < config->system_metrics_sample_interval_seconds) {
        set_error(error, error_len, "systemMetrics.heartbeatSeconds must be >= sampleIntervalSeconds");
        return 0;
    }
    if (config->system_metrics_change_percent < 1 || config->system_metrics_change_percent > 100) {
        set_error(error, error_len, "systemMetrics.changePercent must be between 1 and 100");
        return 0;
    }
    if (config->memos_enabled && (config->memos_text_root[0] == '\0' || config->memos_voice_root[0] == '\0')) {
        set_error(error, error_len, "memos.textRoot and memos.voiceRoot must be set when enabled");
        return 0;
    }
    if (config->memos_max > C300X_MAX_VOICEMAIL_MESSAGES) {
        set_error(error, error_len, "memos.maxMemos exceeds native limit");
        return 0;
    }
    return 1;
}

static void write_json_string(FILE *file, const char *value)
{
    fputc('"', file);
    for (size_t index = 0; value[index] != '\0'; index++) {
        unsigned char ch = (unsigned char)value[index];
        if (ch == '"' || ch == '\\') {
            fputc('\\', file);
            fputc(ch, file);
        } else if (ch == '\n') {
            fputs("\\n", file);
        } else if (ch == '\r') {
            fputs("\\r", file);
        } else if (ch == '\t') {
            fputs("\\t", file);
        } else if (ch < 0x20) {
            fprintf(file, "\\u%04x", ch);
        } else {
            fputc(ch, file);
        }
    }
    fputc('"', file);
}

static void write_activation_item(
    FILE *file,
    const struct c300x_activation *activation,
    const char *suffix
)
{
    fprintf(file, "      {\"id\": ");
    write_json_string(file, activation->id);
    fprintf(file, ",\"name\": ");
    write_json_string(file, activation->name);
    fprintf(file, ",\"type\": ");
    write_json_string(file, activation->type);
    fprintf(file, ",\"addressMode\": ");
    write_json_string(file, activation->address_mode);
    if (activation->address[0] != '\0') {
        fprintf(file, ",\"address\": ");
        write_json_string(file, activation->address);
    }
    fprintf(file, ",\"pressCommand\": ");
    write_json_string(file, activation->press_command);
    fprintf(file, ",\"releaseCommand\": ");
    write_json_string(file, activation->release_command);
    fprintf(file, ",\"holdMs\": %d}%s\n", activation->hold_ms, suffix);
}

static const char *persisted_api_token(const struct c300x_config *config)
{
    return config->api_token_from_env ? config->api_file_token : config->api_token;
}

static int activations_equal(
    const struct c300x_activation *left,
    const struct c300x_activation *right
)
{
    return strcmp(left->id, right->id) == 0
        && strcmp(left->name, right->name) == 0
        && strcmp(left->type, right->type) == 0
        && strcmp(left->address_mode, right->address_mode) == 0
        && strcmp(left->address, right->address) == 0
        && strcmp(left->press_command, right->press_command) == 0
        && strcmp(left->release_command, right->release_command) == 0
        && left->hold_ms == right->hold_ms;
}

static int activation_lists_equal(
    const struct c300x_config *left,
    const struct c300x_config *right
)
{
    if (left->activations_enabled != right->activations_enabled
        || left->activations_count != right->activations_count) {
        return 0;
    }
    for (int index = 0; index < left->activations_count; index++) {
        if (!activations_equal(&left->activations[index], &right->activations[index])) {
            return 0;
        }
    }
    return 1;
}

int c300x_config_persisted_equal(
    const struct c300x_config *left,
    const struct c300x_config *right
)
{
    for (const struct field *field = FIELDS; field < FIELDS_END; field++) {
        int equal;

        switch (field->type) {
        case FIELD_OLD_PORT:
        case FIELD_STEP:
            continue;
        case FIELD_ITEMS:
            equal = activation_lists_equal(left, right);
            break;
        case FIELD_PORT:
            equal = *field_port(left, field) == *field_port(right, field);
            break;
        case FIELD_BOOL:
        case FIELD_BOOL_IF_FALSE:
        case FIELD_POSITIVE:
        case FIELD_ZERO:
            equal = *field_number(left, field) == *field_number(right, field);
            break;
        case FIELD_API_TOKEN:
            equal = strcmp(persisted_api_token(left), persisted_api_token(right)) == 0;
            break;
        default:
            equal = strcmp(field_text(left, field), field_text(right, field)) == 0;
            break;
        }
        if (!equal) {
            return 0;
        }
    }
    return 1;
}

static void write_field_value(FILE *file, const struct field *field, const struct c300x_config *config)
{
    switch (field->type) {
    case FIELD_ITEMS:
        fputs("[\n", file);
        for (int index = 0; index < config->activations_count; index++) {
            write_activation_item(
                file,
                &config->activations[index],
                index + 1 < config->activations_count ? "," : ""
            );
        }
        fputs("    ]", file);
        break;
    case FIELD_BOOL:
    case FIELD_BOOL_IF_FALSE:
        fputs(*field_number(config, field) ? "true" : "false", file);
        break;
    case FIELD_PORT:
        fprintf(file, "%u", *field_port(config, field));
        break;
    case FIELD_POSITIVE:
    case FIELD_ZERO:
        fprintf(file, "%d", *field_number(config, field));
        break;
    case FIELD_API_TOKEN:
        write_json_string(file, persisted_api_token(config));
        break;
    default:
        write_json_string(file, field_text(config, field));
        break;
    }
}

static int field_written(const struct field *field, const struct c300x_config *config)
{
    if (field->type == FIELD_STATION_ID) {
        return field_text(config, field)[0] != '\0';
    }
    if (field->type == FIELD_BOOL_IF_FALSE) {
        return !__atomic_load_n(field_number(config, field), __ATOMIC_RELAXED);
    }
    return field->type != FIELD_STEP && field->type != FIELD_OLD_PORT;
}

/* path is object, or a key below it. */
static int path_below(const char *path, const char *object)
{
    size_t len = strlen(object);
    return strncmp(path, object, len) == 0 && (path[len] == '.' || path[len] == '\0');
}

static int objects_around(const char *path)
{
    int count = 0;
    for (; *path != '\0'; path++) {
        count += *path == '.';
    }
    return count;
}

/* The key's own object is written on one line. */
static int on_one_line(const struct field *field)
{
    size_t object_len = (size_t)(strrchr(field->path, '.') - field->path);

    for (size_t index = 0; index < sizeof(ONE_LINE_OBJECTS) / sizeof(ONE_LINE_OBJECTS[0]); index++) {
        if (strlen(ONE_LINE_OBJECTS[index]) == object_len
            && strncmp(field->path, ONE_LINE_OBJECTS[index], object_len) == 0) {
            return 1;
        }
    }
    return 0;
}

/* Closes the objects around the key last written, down to the outer keep. */
static void close_objects(FILE *file, const struct field *field, int keep)
{
    int around = objects_around(field->path);

    for (int level = around; level > keep; level--) {
        if (level == around && on_one_line(field)) {
            fputc('}', file);
        } else {
            fprintf(file, "\n%*s}", 2 * level, "");
        }
    }
}

/* Writes one key after the one written before it: closes the objects the two
 * do not share, opens the ones this key needs, two spaces per level. */
static void write_field(
    FILE *file,
    const struct field *previous,
    const struct field *field,
    const struct c300x_config *config
)
{
    const char *name = field->path;
    int around = objects_around(name);
    int one_line = on_one_line(field);
    int shared = 0;

    if (previous != NULL) {
        for (size_t index = 0; name[index] != '\0' && name[index] == previous->path[index]; index++) {
            shared += name[index] == '.';
        }
        close_objects(file, previous, shared);
        fputs(one_line && shared == around ? "," : ",\n", file);
    }
    for (int level = 0; level <= around; level++) {
        size_t len = strcspn(name, ".");
        if (level >= shared) {
            if (!(one_line && level == around)) {
                fprintf(file, "%*s", 2 * (level + 1), "");
            }
            fprintf(file, "\"%.*s\": ", (int)len, name);
            if (level < around) {
                fputs(one_line && level == around - 1 ? "{" : "{\n", file);
            }
        }
        name += len + (level < around);
    }
    write_field_value(file, field, config);
}

static void write_config(FILE *file, const struct c300x_config *config)
{
    const struct field *previous = NULL;

    fputs("{\n", file);
    for (size_t index = 0; index < sizeof(SAVE_ORDER) / sizeof(SAVE_ORDER[0]); index++) {
        for (const struct field *field = FIELDS; field < FIELDS_END; field++) {
            if (field_written(field, config) && path_below(field->path, SAVE_ORDER[index])) {
                write_field(file, previous, field, config);
                previous = field;
            }
        }
    }
    close_objects(file, previous, 0);
    fputs("\n}\n", file);
}

static int files_equal(const char *left_path, const char *right_path)
{
    FILE *left = fopen(left_path, "rb");
    FILE *right = fopen(right_path, "rb");
    unsigned char left_buffer[4096];
    unsigned char right_buffer[4096];
    int equal = 1;

    if (left == NULL || right == NULL) {
        if (left != NULL) {
            fclose(left);
        }
        if (right != NULL) {
            fclose(right);
        }
        return 0;
    }

    while (1) {
        size_t left_read = fread(left_buffer, 1, sizeof(left_buffer), left);
        size_t right_read = fread(right_buffer, 1, sizeof(right_buffer), right);

        if (left_read != right_read || memcmp(left_buffer, right_buffer, left_read) != 0) {
            equal = 0;
            break;
        }
        if (left_read < sizeof(left_buffer)) {
            if (ferror(left) || ferror(right)) {
                equal = 0;
            }
            break;
        }
    }

    fclose(left);
    fclose(right);
    return equal;
}

static int read_config_file_metadata(
    const char *path,
    mode_t *mode,
    uid_t *uid,
    gid_t *gid
)
{
    c300x_file_stat status;

    if (c300x_path_stat(path, &status) != 0) {
        return 0;
    }
    if (mode != NULL) {
        *mode = status.st_mode;
    }
    if (uid != NULL) {
        *uid = status.st_uid;
    }
    if (gid != NULL) {
        *gid = status.st_gid;
    }
    return 1;
}

static int ensure_config_mode(
    const char *path,
    char *error,
    size_t error_len,
    int *changed
)
{
    c300x_file_stat status;
    /* The mode is read and set on one descriptor, so both are the same file. */
    int fd = open(path, O_RDONLY | O_NONBLOCK | O_NOCTTY | O_CLOEXEC);
    int ok;

    if (fd < 0) {
        return 1;
    }
    if (c300x_fd_stat(fd, &status) != 0) {
        close(fd);
        return 1;
    }
    if ((status.st_mode & 07777) == 0600) {
        close(fd);
        return 1;
    }
    ok = fchmod(fd, 0600) == 0;
    close(fd);
    if (!ok) {
        set_error(error, error_len, "unable to set config file mode");
        return 0;
    }
    if (changed != NULL) {
        *changed = 1;
    }
    return 1;
}

static int save_config_internal(
    const struct c300x_config *config,
    char *error,
    size_t error_len,
    int *changed
)
{
    char temporary_path[C300X_MAX_PATH_LEN + 16];
    FILE *file;
    uid_t owner_uid = 0;
    gid_t owner_gid = 0;
    int have_owner = 0;
    int fd;

    if (changed != NULL) {
        *changed = 0;
    }
    if (config->config_path[0] == '\0') {
        set_error(error, error_len, "config path is not set");
        return 0;
    }
    if (snprintf(temporary_path, sizeof(temporary_path), "%s.tmp.XXXXXX", config->config_path) >= (int)sizeof(temporary_path)) {
        set_error(error, error_len, "config path is too long");
        return 0;
    }
    have_owner = read_config_file_metadata(
        config->config_path,
        NULL,
        &owner_uid,
        &owner_gid
    );
    if (!have_owner && errno != ENOENT) {
        set_error(error, error_len, "unable to read config file metadata");
        return 0;
    }
    /* mkstemp uses O_EXCL and mode 0600, before any secret reaches disk. */
    fd = mkstemp(temporary_path);
    if (fd < 0) {
        set_error(error, error_len, "unable to create temporary config file");
        return 0;
    }
    if (fcntl(fd, F_SETFD, FD_CLOEXEC) != 0
        || (have_owner && fchown(fd, owner_uid, owner_gid) != 0)
        || fchmod(fd, 0600) != 0) {
        close(fd);
        (void)unlink(temporary_path);
        set_error(error, error_len, "unable to secure temporary config file or preserve owner");
        return 0;
    }
    file = fdopen(fd, "w");
    if (file == NULL) {
        close(fd);
        (void)unlink(temporary_path);
        set_error(error, error_len, "unable to open temporary config file");
        return 0;
    }

    write_config(file, config);

    if (ferror(file)) {
        (void)fclose(file);
        (void)unlink(temporary_path);
        set_error(error, error_len, "unable to write temporary config file");
        return 0;
    }
    if (fflush(file) != 0 || fsync(fileno(file)) != 0) {
        (void)fclose(file);
        (void)unlink(temporary_path);
        set_error(error, error_len, "unable to flush temporary config file");
        return 0;
    }
    if (fclose(file) != 0) {
        (void)unlink(temporary_path);
        set_error(error, error_len, "unable to write temporary config file");
        return 0;
    }
    if (files_equal(temporary_path, config->config_path)) {
        (void)unlink(temporary_path);
        return ensure_config_mode(config->config_path, error, error_len, changed);
    }
    if (rename(temporary_path, config->config_path) != 0) {
        (void)unlink(temporary_path);
        set_error(error, error_len, "unable to replace config file");
        return 0;
    }
    if (changed != NULL) {
        *changed = 1;
    }
    return 1;
}

int c300x_save_display_feedback(struct c300x_config *live, int enabled,
                                char *error, size_t error_len, int *changed)
{
    if (changed != NULL) *changed = 0;
    if (enabled != 0 && enabled != 1) {
        set_error(error, error_len, "feedback preference must be a boolean");
        return 0;
    }
    if (live->display_feedback_enabled == enabled) return 1;
    struct c300x_config *desired = calloc(1, sizeof(*desired));
    if (desired == NULL) { set_error(error, error_len, "out_of_memory"); return 0; }
    /* Preserve persisted changes awaiting restart rather than saving live state. */
    int ok = c300x_load_config(live->config_path, desired, error, error_len);
    if (ok) {
        desired->display_feedback_enabled = enabled;
        ok = c300x_save_config_if_changed(desired, error, error_len, changed);
    }
    if (ok) live->display_feedback_enabled = enabled;
    free(desired);
    return ok;
}

int c300x_save_wifi_power_save(struct c300x_config *live, int enabled,
                               char *error, size_t error_len, int *changed)
{
    if (changed != NULL) *changed = 0;
    if (enabled != 0 && enabled != 1) {
        set_error(error, error_len, "wifi.powerSave must be a boolean");
        return 0;
    }
    if (live->wifi_power_save == enabled) return 1;
    struct c300x_config *desired = calloc(1, sizeof(*desired));
    if (desired == NULL) { set_error(error, error_len, "out_of_memory"); return 0; }
    /* Preserve persisted changes awaiting restart rather than saving live state. */
    int ok = c300x_load_config(live->config_path, desired, error, error_len);
    if (ok) {
        desired->wifi_power_save = enabled;
        ok = c300x_save_config_if_changed(desired, error, error_len, changed);
    }
    if (ok) live->wifi_power_save = enabled;
    free(desired);
    return ok;
}

int c300x_save_video_resolution(struct c300x_config *live, int live_high, int ring_high,
                                char *error, size_t error_len, int *changed)
{
    if (changed != NULL) *changed = 0;
    if ((live_high != 0 && live_high != 1) || (ring_high != 0 && ring_high != 1)) {
        set_error(error, error_len, "video resolution must be a boolean");
        return 0;
    }
    if (live_high && c300x_device_camera_resolution_fixed()) {
        set_error(error, error_len, "high resolution is not available on this firmware");
        return 0;
    }
    if (__atomic_load_n(&live->video_av_high_resolution, __ATOMIC_RELAXED) == live_high
        && __atomic_load_n(&live->video_av_ring_high_resolution, __ATOMIC_RELAXED) == ring_high) {
        return 1;
    }
    struct c300x_config *desired = calloc(1, sizeof(*desired));
    if (desired == NULL) { set_error(error, error_len, "out_of_memory"); return 0; }
    /* Preserve persisted changes awaiting restart rather than saving live state. */
    int ok = c300x_load_config(live->config_path, desired, error, error_len);
    if (ok) {
        desired->video_av_high_resolution = live_high;
        desired->video_av_ring_high_resolution = ring_high;
        ok = c300x_save_config_if_changed(desired, error, error_len, changed);
    }
    if (ok) {
        __atomic_store_n(&live->video_av_high_resolution, live_high, __ATOMIC_RELAXED);
        __atomic_store_n(&live->video_av_ring_high_resolution, ring_high, __ATOMIC_RELAXED);
    }
    free(desired);
    return ok;
}

int c300x_save_mqtt_config(const struct c300x_config *live, const struct c300x_config *updated,
                          char *error, size_t error_len, int *changed)
{
    if (!live->restart_required) return c300x_save_config_if_changed(updated, error, error_len, changed);
    struct c300x_config *desired = calloc(1, sizeof(*desired));
    if (desired == NULL) { set_error(error, error_len, "out_of_memory"); return 0; }
    int ok = c300x_load_config(live->config_path, desired, error, error_len);
    if (ok) {
#define COPY_MQTT_DELTA(field) \
        if (memcmp(&live->field, &updated->field, sizeof(live->field)) != 0) \
            memcpy(&desired->field, &updated->field, sizeof(desired->field))
        COPY_MQTT_DELTA(mqtt_enabled);
        COPY_MQTT_DELTA(mqtt_host);
        COPY_MQTT_DELTA(mqtt_port);
        COPY_MQTT_DELTA(mqtt_username);
        COPY_MQTT_DELTA(mqtt_password);
        COPY_MQTT_DELTA(mqtt_client_id);
        COPY_MQTT_DELTA(mqtt_command_host);
        COPY_MQTT_DELTA(mqtt_command_port);
        COPY_MQTT_DELTA(mqtt_command_topic);
        COPY_MQTT_DELTA(mqtt_event_topic);
        COPY_MQTT_DELTA(mqtt_json_event_topic);
        COPY_MQTT_DELTA(mqtt_status_topic);
        COPY_MQTT_DELTA(mqtt_availability_topic);
        COPY_MQTT_DELTA(mqtt_qos);
        COPY_MQTT_DELTA(mqtt_keepalive_seconds);
        COPY_MQTT_DELTA(mqtt_reconnect_initial_seconds);
        COPY_MQTT_DELTA(mqtt_reconnect_max_seconds);
#undef COPY_MQTT_DELTA
        ok = c300x_save_config_if_changed(desired, error, error_len, changed);
    }
    free(desired);
    return ok;
}

int c300x_normalize_config(const struct c300x_config *live, char *error, size_t error_len, int *changed)
{
    /* An empty MQTT delta preserves every persisted field awaiting restart. */
    return c300x_save_mqtt_config(live, live, error, error_len, changed);
}

int c300x_save_config_if_changed(
    const struct c300x_config *config,
    char *error,
    size_t error_len,
    int *changed
)
{
    return save_config_internal(config, error, error_len, changed);
}
