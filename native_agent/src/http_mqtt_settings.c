#include "http_mqtt_settings.h"

#include "http_runtime.h"
#include "http_settings.h"
#include "detached_command.h"
#include "file_io.h"
#include "http_auth.h"
#include "json_util.h"
#include "legacy_bridge.h"
#include "proc_probe.h"
#include "string_util.h"
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define C300X_LEGACY_MQTT_DIR C300X_FOREIGN_ROOT "/etc/tcpdump2mqtt"
#define C300X_LEGACY_MQTT_CONFIG C300X_LEGACY_MQTT_DIR "/TcpDump2Mqtt.conf"
#define C300X_LEGACY_MQTT_SCRIPT C300X_LEGACY_MQTT_DIR "/TcpDump2Mqtt.sh"
#define C300X_LEGACY_MQTT_BACKUP_DIR "/home/bticino/cfg/extra/c300x-device-file-backups/legacy-mqtt"
#define C300X_LEGACY_MQTT_BACKUP_MARKER "/home/bticino/cfg/extra/c300x-device-file-backups/legacy-mqtt/.complete"
static int legacy_mqtt_installed(void);
static int legacy_mqtt_startup_enabled(void);
static int legacy_mqtt_running(void);

void handle_mqtt_status(
    int client_fd,
    const struct c300x_config *config,
    const struct agent_runtime *runtime
)
{
    enum { MQTT_STATUS_BODY_LEN = 16384 };
    struct mqtt_status_workspace {
        char client_id[C300X_JSON_QUOTED_LEN(C300X_MAX_TOKEN_LEN)];
        char command_topic[C300X_JSON_QUOTED_LEN(C300X_MAX_PATH_LEN)];
        char event_topic[C300X_JSON_QUOTED_LEN(C300X_MAX_PATH_LEN)];
        char json_event_topic[C300X_JSON_QUOTED_LEN(C300X_MAX_PATH_LEN)];
        char status_topic[C300X_JSON_QUOTED_LEN(C300X_MAX_PATH_LEN)];
        char availability_topic[C300X_JSON_QUOTED_LEN(C300X_MAX_PATH_LEN)];
        char command_host[C300X_JSON_QUOTED_LEN(C300X_MAX_HOST_LEN)];
        char body[MQTT_STATUS_BODY_LEN];
    };
    struct mqtt_status_workspace *workspace = calloc(1, sizeof(*workspace));
    int written;

    if (workspace == NULL) {
        send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"out_of_memory\"}\n");
        return;
    }
    c300x_json_string(config->mqtt_client_id, workspace->client_id, sizeof(workspace->client_id));
    c300x_json_string(config->mqtt_command_topic, workspace->command_topic, sizeof(workspace->command_topic));
    c300x_json_string(config->mqtt_event_topic, workspace->event_topic, sizeof(workspace->event_topic));
    c300x_json_string(config->mqtt_json_event_topic, workspace->json_event_topic, sizeof(workspace->json_event_topic));
    c300x_json_string(config->mqtt_status_topic, workspace->status_topic, sizeof(workspace->status_topic));
    c300x_json_string(
        config->mqtt_availability_topic,
        workspace->availability_topic,
        sizeof(workspace->availability_topic)
    );
    c300x_json_string(config->mqtt_command_host, workspace->command_host, sizeof(workspace->command_host));
    written = snprintf(
        workspace->body,
        sizeof(workspace->body),
        "{"
        "\"ok\":true,"
        "\"enabled\":%s,"
        "\"configured\":%s,"
        "\"connected\":%s,"
        "\"subscribed\":%s,"
        "\"host_configured\":%s,"
        "\"username_configured\":%s,"
        "\"password_configured\":%s,"
        "\"port\":%u,"
        "\"client_id\":%s,"
        "\"command_host\":%s,"
        "\"command_port\":%u,"
        "\"topics\":{\"command\":%s,\"event\":%s,\"json_event\":%s,\"status\":%s,\"availability\":%s},"
        "\"qos\":%d,"
        "\"keepalive_seconds\":%d,"
        "\"reconnect_initial_seconds\":%d,"
        "\"reconnect_max_seconds\":%d,"
        "\"legacy_installed\":%s,"
        "\"legacy_enabled\":%s,"
        "\"legacy_running\":%s,"
        "\"exclusive\":true"
        "}\n",
        config->mqtt_enabled ? "true" : "false",
        (config->mqtt_host[0] != '\0') ? "true" : "false",
        (runtime != NULL && runtime->mqtt.connected) ? "true" : "false",
        (runtime != NULL && runtime->mqtt.subscribed) ? "true" : "false",
        config->mqtt_host[0] != '\0' ? "true" : "false",
        config->mqtt_username[0] != '\0' ? "true" : "false",
        config->mqtt_password[0] != '\0' ? "true" : "false",
        config->mqtt_port,
        workspace->client_id,
        workspace->command_host,
        config->mqtt_command_port,
        workspace->command_topic,
        workspace->event_topic,
        workspace->json_event_topic,
        workspace->status_topic,
        workspace->availability_topic,
        config->mqtt_qos,
        config->mqtt_keepalive_seconds,
        config->mqtt_reconnect_initial_seconds,
        config->mqtt_reconnect_max_seconds,
        legacy_mqtt_installed() ? "true" : "false",
        legacy_mqtt_startup_enabled() ? "true" : "false",
        legacy_mqtt_running() ? "true" : "false"
    );
    if (written < 0 || written >= (int)sizeof(workspace->body)) {
        send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"mqtt_status_too_large\"}\n");
        free(workspace);
        return;
    }
    send_json(client_fd, 200, "OK", workspace->body);
    free(workspace);
}

static int mqtt_runtime_config_is_valid(const struct c300x_config *config, const char **error)
{
    if (config->mqtt_enabled && config->mqtt_host[0] == '\0') {
        *error = "mqtt_host_required";
        return 0;
    }
    if (config->mqtt_enabled && config->mqtt_client_id[0] == '\0') {
        *error = "mqtt_client_id_required";
        return 0;
    }
    if (config->mqtt_enabled && config->mqtt_command_topic[0] != '\0' && config->mqtt_command_host[0] == '\0') {
        *error = "mqtt_command_host_required";
        return 0;
    }
    if (config->mqtt_enabled && config->mqtt_command_topic[0] == '\0' && config->mqtt_event_topic[0] == '\0') {
        *error = "mqtt_topic_required";
        return 0;
    }
    if (config->mqtt_qos != 0) {
        *error = "mqtt_qos_unsupported";
        return 0;
    }
    if (config->mqtt_keepalive_seconds < 10) {
        *error = "mqtt_keepalive_too_low";
        return 0;
    }
    if (config->mqtt_reconnect_initial_seconds < 1) {
        *error = "mqtt_reconnect_initial_too_low";
        return 0;
    }
    if (config->mqtt_reconnect_max_seconds < config->mqtt_reconnect_initial_seconds) {
        *error = "mqtt_reconnect_max_too_low";
        return 0;
    }
    return 1;
}

#define legacy_mqtt_link_rw() ((void)c300x_legacy_mqtt_link_remount("rw"))
#define legacy_mqtt_link_ro() ((void)c300x_legacy_mqtt_link_remount("ro"))

static int legacy_mqtt_installed(void)
{
    return path_exists(C300X_LEGACY_MQTT_SCRIPT)
        || path_exists(C300X_LEGACY_MQTT_DIR)
        || path_exists(C300X_LEGACY_MQTT_INIT_LINK)
        || path_exists("/home/root/filter.py");
}

static int legacy_mqtt_startup_enabled(void)
{
    return path_exists(C300X_LEGACY_MQTT_INIT_LINK);
}

static int legacy_mqtt_backup_available(void)
{
    return path_exists(C300X_LEGACY_MQTT_BACKUP_MARKER);
}

static int legacy_mqtt_bridge_running(void)
{
    return c300x_process_cmdline_contains("TcpDump2Mqtt")
        || c300x_process_cmdline_contains("StartMqttSend")
        || c300x_process_cmdline_contains("StartMqttReceive");
}

static int legacy_mqtt_running(void)
{
    return legacy_mqtt_bridge_running();
}

int flexisip_restart_marker_present(void)
{
    return c300x_file_contains_literal(C300X_FLEXISIP_INIT_SCRIPT, C300X_FLEXISIP_RESTART_MARKER);
}

int flexisip_backup_marker_present(void)
{
    return c300x_file_contains_literal(C300X_FLEXISIP_INIT_BACKUP, C300X_FLEXISIP_RESTART_MARKER);
}

const char *flexisip_reference_state(void)
{
    int has_script = path_exists(C300X_FLEXISIP_INIT_SCRIPT);
    int has_backup = path_exists(C300X_FLEXISIP_INIT_BACKUP);
    int active_marker = flexisip_restart_marker_present();
    int backup_marker = flexisip_backup_marker_present();

    if (!has_script) {
        return "missing";
    }
    if (has_backup && active_marker && !backup_marker) {
        return "legacy_mqtt_patch";
    }
    if (!has_backup && !active_marker) {
        return "stock_or_unpatched";
    }
    if (has_backup && !active_marker && !backup_marker) {
        return "backup_without_active_marker";
    }
    if (backup_marker) {
        return "unexpected_backup_marker";
    }
    return "marker_without_backup";
}

static void legacy_mqtt_stop_processes(void)
{
    int status;

    status = system("pkill -f StartMqttSend >/dev/null 2>&1");
    (void)status;
    status = system("pkill -f StartMqttReceive >/dev/null 2>&1");
    (void)status;
    status = system("pkill -f TcpDump2Mqtt >/dev/null 2>&1");
    (void)status;
}

static int copy_trimmed_config_value(char *target, size_t target_len, const char *value)
{
    char buffer[512];
    char *trimmed;
    size_t len;

    if (target_len == 0 || value == NULL) {
        return 0;
    }
    if (snprintf(buffer, sizeof(buffer), "%s", value) >= (int)sizeof(buffer)) {
        return 0;
    }
    trimmed = (char *)c300x_trim_ascii(buffer);
    len = strlen(trimmed);
    if (
        len >= 2
        && ((trimmed[0] == '"' && trimmed[len - 1] == '"') || (trimmed[0] == '\'' && trimmed[len - 1] == '\''))
    ) {
        trimmed[len - 1] = '\0';
        trimmed++;
        trimmed = (char *)c300x_trim_ascii(trimmed);
    }
    if (strlen(trimmed) >= target_len) {
        return 0;
    }
    snprintf(target, target_len, "%s", trimmed);
    return 1;
}

static int legacy_mqtt_copy_nonempty_value(char *target, size_t target_len, const char *value, int *imported)
{
    char buffer[512];

    if (!copy_trimmed_config_value(buffer, sizeof(buffer), value)) {
        return 0;
    }
    if (buffer[0] == '\0') {
        return 1;
    }
    if (strlen(buffer) >= target_len) {
        return 0;
    }
    c300x_copy_string(target, target_len, buffer);
    if (imported != NULL) {
        *imported = 1;
    }
    return 1;
}

static int legacy_mqtt_copy_optional_value(char *target, size_t target_len, const char *value, int *imported)
{
    if (!copy_trimmed_config_value(target, target_len, value)) {
        return 0;
    }
    if (imported != NULL) {
        *imported = 1;
    }
    return 1;
}

static int legacy_mqtt_import_port(const char *value, uint16_t *port, int *imported)
{
    char buffer[32];
    char *end = NULL;
    long parsed;

    if (!copy_trimmed_config_value(buffer, sizeof(buffer), value)) {
        return 0;
    }
    if (buffer[0] == '\0') {
        return 1;
    }
    errno = 0;
    parsed = strtol(buffer, &end, 10);
    if (errno != 0 || end == NULL || *end != '\0' || parsed <= 0 || parsed > 65535) {
        return 0;
    }
    *port = (uint16_t)parsed;
    if (imported != NULL) {
        *imported = 1;
    }
    return 1;
}

static int legacy_mqtt_import_config(struct c300x_config *updated, int *imported)
{
    char content[8192];
    char *line;
    char *saveptr = NULL;
    int truncated = 0;

    if (imported != NULL) {
        *imported = 0;
    }
    if (!path_exists(C300X_LEGACY_MQTT_CONFIG)) {
        return 1;
    }
    if (!read_bounded_text_file(C300X_LEGACY_MQTT_CONFIG, content, sizeof(content), &truncated) || truncated) {
        return 0;
    }
    line = strtok_r(content, "\n", &saveptr);
    while (line != NULL) {
        char *trimmed = (char *)c300x_trim_ascii(line);
        char *equals;
        char *key;
        char *value;

        if (trimmed[0] == '\0' || trimmed[0] == '#') {
            line = strtok_r(NULL, "\n", &saveptr);
            continue;
        }
        equals = strchr(trimmed, '=');
        if (equals == NULL) {
            line = strtok_r(NULL, "\n", &saveptr);
            continue;
        }
        *equals = '\0';
        key = (char *)c300x_trim_ascii(trimmed);
        value = (char *)c300x_trim_ascii(equals + 1);

        if (strcmp(key, "MQTT_HOST") == 0) {
            if (!legacy_mqtt_copy_nonempty_value(updated->mqtt_host, sizeof(updated->mqtt_host), value, imported)) {
                return 0;
            }
        } else if (strcmp(key, "MQTT_PORT") == 0) {
            if (!legacy_mqtt_import_port(value, &updated->mqtt_port, imported)) {
                return 0;
            }
        } else if (strcmp(key, "MQTT_USER") == 0) {
            if (!legacy_mqtt_copy_optional_value(updated->mqtt_username, sizeof(updated->mqtt_username), value, imported)) {
                return 0;
            }
        } else if (strcmp(key, "MQTT_PASS") == 0) {
            if (!legacy_mqtt_copy_optional_value(updated->mqtt_password, sizeof(updated->mqtt_password), value, imported)) {
                return 0;
            }
        } else if (strcmp(key, "TOPIC_RX") == 0) {
            if (!legacy_mqtt_copy_nonempty_value(updated->mqtt_command_topic, sizeof(updated->mqtt_command_topic), value, imported)) {
                return 0;
            }
        } else if (strcmp(key, "TOPIC_DUMP") == 0) {
            if (!legacy_mqtt_copy_nonempty_value(updated->mqtt_event_topic, sizeof(updated->mqtt_event_topic), value, imported)) {
                return 0;
            }
        } else if (strcmp(key, "TOPIC_STARTD") == 0) {
            if (!legacy_mqtt_copy_nonempty_value(updated->mqtt_status_topic, sizeof(updated->mqtt_status_topic), value, imported)) {
                return 0;
            }
        } else if (strcmp(key, "TOPIC_LASTWILL") == 0) {
            if (!legacy_mqtt_copy_nonempty_value(updated->mqtt_availability_topic, sizeof(updated->mqtt_availability_topic), value, imported)) {
                return 0;
            }
        }
        line = strtok_r(NULL, "\n", &saveptr);
    }
    return 1;
}

static int legacy_mqtt_restore_from_backup(int *changed)
{
    char current[256];
    ssize_t len;

    if (changed != NULL) {
        *changed = 0;
    }
    if (!legacy_mqtt_backup_available()) {
        return 0;
    }
    if (path_exists(C300X_LEGACY_MQTT_BACKUP_DIR "/etc/tcpdump2mqtt")
        && !c300x_run_shell_command(
            "rm -rf /etc/tcpdump2mqtt "
            "&& cp -a " C300X_LEGACY_MQTT_BACKUP_DIR "/etc/tcpdump2mqtt /etc/"
        )) {
        return 0;
    }
    if (path_exists(C300X_LEGACY_MQTT_BACKUP_DIR "/home/root/filter.py")
        && !copy_binary_file(
            C300X_LEGACY_MQTT_BACKUP_DIR "/home/root/filter.py",
            "/home/root/filter.py",
            0700
        )) {
        return 0;
    }
    len = readlink(C300X_LEGACY_MQTT_INIT_LINK, current, sizeof(current) - 1);
    if (len >= 0) {
        current[len] = '\0';
        if (strcmp(current, C300X_LEGACY_MQTT_INIT_TARGET) == 0) {
            if (changed != NULL) {
                *changed = 1;
            }
            return 1;
        }
        if (unlink(C300X_LEGACY_MQTT_INIT_LINK) != 0) {
            return 0;
        }
    } else if (errno != ENOENT) {
        return 0;
    }
    if (symlink(C300X_LEGACY_MQTT_INIT_TARGET, C300X_LEGACY_MQTT_INIT_LINK) != 0) {
        return 0;
    }
    if (changed != NULL) {
        *changed = 1;
    }
    return 1;
}

static int legacy_mqtt_enable_patch(int *changed)
{
    if (changed != NULL) {
        *changed = 0;
    }
    if (!path_exists(C300X_LEGACY_MQTT_SCRIPT)) {
        if (!legacy_mqtt_restore_from_backup(changed)) {
            return 0;
        }
    }
    return c300x_legacy_mqtt_start_on(changed);
}

static int legacy_mqtt_disable_patch(int *changed)
{
    if (changed != NULL) {
        *changed = 0;
    }
    return c300x_legacy_mqtt_start_off(changed);
}

void handle_legacy_mqtt_status(
    int client_fd,
    const struct c300x_config *config
)
{
    char body[1024];
    int flexisip_backup_available = path_exists(C300X_FLEXISIP_INIT_BACKUP);
    int flexisip_restart_marker = flexisip_restart_marker_present();

    snprintf(
        body,
        sizeof(body),
        "{\"ok\":true,\"available\":true,\"installed\":%s,\"enabled\":%s,\"running\":%s,\"backup_available\":%s,\"native_enabled\":%s,\"exclusive\":true,\"script_path\":\"%s\",\"init_link\":\"%s\",\"flexisip_backup_available\":%s,\"flexisip_restart_marker\":%s,\"flexisip_reference_state\":\"%s\",\"bridge_blocked\":%s,\"watchdog\":%s}\n",
        legacy_mqtt_installed() ? "true" : "false",
        legacy_mqtt_startup_enabled() ? "true" : "false",
        legacy_mqtt_running() ? "true" : "false",
        legacy_mqtt_backup_available() ? "true" : "false",
        (config != NULL && config->mqtt_enabled) ? "true" : "false",
        C300X_LEGACY_MQTT_SCRIPT,
        C300X_LEGACY_MQTT_INIT_LINK,
        flexisip_backup_available ? "true" : "false",
        flexisip_restart_marker ? "true" : "false",
        flexisip_reference_state(),
        c300x_legacy_bridge_blocked() ? "true" : "false",
        c300x_legacy_bridge_watchdog() ? "true" : "false"
    );
    send_json(client_fd, 200, "OK", body);
}

void handle_legacy_mqtt_post(
    int client_fd,
    struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    struct c300x_config *updated = NULL;
    int enabled = 0;
    int changed = 0;
    int native_config_changed = 0;
    int should_start_bridge = 0;
    int should_stop_legacy = 0;
    int bridge_was_running = 0;
    char error[C300X_MAX_ERROR_LEN];

    if (!maintenance_authorized(config, request)) {
        send_maintenance_unauthorized(client_fd);
        return;
    }
    if (config_write_waits(runtime, client_fd)) return;
    if (!c300x_json_bool_field(request->body, "enabled", &enabled)) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"enabled_required\"}\n");
        return;
    }
    if (enabled && !path_exists(C300X_LEGACY_MQTT_SCRIPT) && !legacy_mqtt_backup_available()) {
        send_json(client_fd, 409, "Conflict", "{\"ok\":false,\"error\":\"legacy_mqtt_backup_missing\"}\n");
        return;
    }
    /* Switch the files first: a failure leaves the bridge that ran. */
    bridge_was_running = legacy_mqtt_bridge_running();
    legacy_mqtt_link_rw();
    if (enabled) {
        if (!legacy_mqtt_enable_patch(&changed)) {
            legacy_mqtt_link_ro();
            send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"legacy_mqtt_enable_failed\"}\n");
            return;
        }
        should_start_bridge = !bridge_was_running;
    } else {
        if (!legacy_mqtt_disable_patch(&changed)) {
            legacy_mqtt_link_ro();
            send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"legacy_mqtt_disable_failed\"}\n");
            return;
        }
        should_stop_legacy = 1;
    }
    legacy_mqtt_link_ro();
    if (enabled && config->mqtt_enabled) {
        updated = calloc(1, sizeof(*updated));
        if (updated != NULL) {
            *updated = *config;
            updated->mqtt_enabled = 0;
        }
        snprintf(error, sizeof(error), "out_of_memory");
        if (updated == NULL || !c300x_save_mqtt_config(config, updated, error, sizeof(error), &native_config_changed)) {
            char error_json[C300X_JSON_QUOTED_LEN(C300X_MAX_ERROR_LEN)];
            char body[2048];
            c300x_json_string(error, error_json, sizeof(error_json));
            snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"config_save_failed\",\"detail\":%s}\n", error_json);
            send_json(client_fd, 500, "Internal Server Error", body);
            free(updated);
            if (changed) { /* Back to the native bridge that was working. */
                legacy_mqtt_link_rw();
                (void)legacy_mqtt_disable_patch(&changed);
                legacy_mqtt_link_ro();
            }
            return;
        }
        *config = *updated;
        free(updated);
        if (runtime != NULL) {
            c300x_mqtt_close(&runtime->mqtt);
        }
        if (native_config_changed) {
            record_agent_write(config, runtime, "config", "mqtt_disabled_for_legacy");
        }
    }
    if (should_stop_legacy) {
        legacy_mqtt_stop_processes();
    }
    if (should_start_bridge) {
        (void)c300x_run_detached_command(C300X_LEGACY_MQTT_SCRIPT, NULL, 0);
    }
    if (changed) {
        record_agent_write(config, runtime, "legacy_mqtt", enabled ? "enable" : "disable");
    }
    handle_legacy_mqtt_status(client_fd, config);
}

void handle_mqtt_migrate_legacy_post(
    int client_fd,
    struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    struct c300x_config *updated;
    char error[C300X_MAX_ERROR_LEN];
    const char *validation_error = NULL;
    char validation_error_json[C300X_JSON_QUOTED_LEN(C300X_MAX_ERROR_LEN)];
    char body[2048];
    int legacy_was_installed;
    int legacy_was_enabled;
    int legacy_was_running;
    int legacy_was_active;
    int imported_config = 0;
    int legacy_changed = 0;
    int config_changed = 0;

    if (!maintenance_authorized(config, request)) {
        send_maintenance_unauthorized(client_fd);
        return;
    }
    if (config_write_waits(runtime, client_fd)) return;
    if (!confirm_matches(request, "migrate_legacy_mqtt")) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"maintenance_confirmation_required\"}\n");
        return;
    }
    updated = malloc(sizeof(*updated));
    if (updated == NULL) {
        send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"out_of_memory\"}\n");
        return;
    }
    *updated = *config;

    legacy_was_installed = legacy_mqtt_installed();
    legacy_was_enabled = legacy_mqtt_startup_enabled();
    legacy_was_running = legacy_mqtt_running();
    legacy_was_active = legacy_was_enabled || legacy_was_running;

    if (legacy_was_active) {
        if (!legacy_mqtt_import_config(updated, &imported_config)) {
            send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"legacy_mqtt_import_failed\"}\n");
            free(updated);
            return;
        }
        if (updated->mqtt_host[0] != '\0') {
            updated->mqtt_enabled = 1;
        }
    }

    if (!mqtt_runtime_config_is_valid(updated, &validation_error)) {
        c300x_json_string(validation_error, validation_error_json, sizeof(validation_error_json));
        snprintf(body, sizeof(body), "{\"ok\":false,\"error\":%s}\n", validation_error_json);
        send_json(client_fd, 400, "Bad Request", body);
        free(updated);
        return;
    }

    if (!c300x_config_persisted_equal(config, updated)) {
        if (!c300x_save_mqtt_config(config, updated, error, sizeof(error), &config_changed)) {
            char error_json[C300X_JSON_QUOTED_LEN(C300X_MAX_ERROR_LEN)];
            c300x_json_string(error, error_json, sizeof(error_json));
            snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"config_save_failed\",\"detail\":%s}\n", error_json);
            send_json(client_fd, 500, "Internal Server Error", body);
            free(updated);
            return;
        }
        *config = *updated;
        if (runtime != NULL) {
            c300x_mqtt_close(&runtime->mqtt);
            c300x_mqtt_reset_retry(&runtime->mqtt);
        }
    }

    if (legacy_was_installed && legacy_was_active) {
        legacy_mqtt_link_rw();
        if (!legacy_mqtt_disable_patch(&legacy_changed)) {
            legacy_mqtt_link_ro();
            send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"legacy_mqtt_disable_failed\"}\n");
            free(updated);
            return;
        }
        legacy_mqtt_link_ro();
        legacy_mqtt_stop_processes();
    }

    if (legacy_changed) {
        record_agent_write(config, runtime, "legacy_mqtt", "migrate_disable");
    }
    if (config_changed) {
        record_agent_write(config, runtime, "config", "mqtt_migrated_from_legacy");
    }

    snprintf(
        body,
        sizeof(body),
        "{"
        "\"ok\":true,"
        "\"available\":true,"
        "\"migrated\":%s,"
        "\"legacy_was_installed\":%s,"
        "\"legacy_was_enabled\":%s,"
        "\"legacy_was_running\":%s,"
        "\"legacy_removed\":false,"
        "\"legacy_disabled\":%s,"
        "\"legacy_backup_available\":%s,"
        "\"imported_config\":%s,"
        "\"native_enabled\":%s,"
        "\"native_configured\":%s"
        "}\n",
        (legacy_changed || config_changed) ? "true" : "false",
        legacy_was_installed ? "true" : "false",
        legacy_was_enabled ? "true" : "false",
        legacy_was_running ? "true" : "false",
        (legacy_changed || (legacy_was_active && !legacy_mqtt_startup_enabled())) ? "true" : "false",
        legacy_mqtt_backup_available() ? "true" : "false",
        imported_config ? "true" : "false",
        config->mqtt_enabled ? "true" : "false",
        config->mqtt_host[0] != '\0' ? "true" : "false"
    );
    send_json(client_fd, 200, "OK", body);
    free(updated);
}

static int maybe_json_mqtt_string(
    const char *body,
    const char *field,
    char *out,
    size_t out_len
)
{
    const char *value;
    if (!c300x_json_find_member(body, body + strlen(body), field, &value)) {
        return 0;
    }
    return c300x_json_decode_string(value, body + strlen(body), out, out_len, NULL) ? 1 : -1;
}

void handle_mqtt_post(
    int client_fd,
    struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    struct c300x_config *updated = NULL;
    char error[C300X_MAX_ERROR_LEN];
    const char *validation_error = NULL;
    char validation_error_json[C300X_JSON_QUOTED_LEN(C300X_MAX_ERROR_LEN)];
    char body[2048];
    int value = 0;
    int port_result;
    int legacy_changed = 0;

#define MQTT_POST_RETURN() \
    do { \
        free(updated); \
        return; \
    } while (0)

    if (!maintenance_authorized(config, request)) {
        send_maintenance_unauthorized(client_fd);
        return;
    }
    if (config_write_waits(runtime, client_fd)) return;
    updated = calloc(1, sizeof(*updated));
    if (updated == NULL) {
        send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"out_of_memory\"}\n");
        MQTT_POST_RETURN();
    }
    *updated = *config;
    if (c300x_json_bool_field(request->body, "enabled", &value) || c300x_json_bool_field(request->body, "mqttEnabled", &value) || c300x_json_bool_field(request->body, "mqtt_enabled", &value)) {
        updated->mqtt_enabled = value;
    }
    if (
        maybe_json_mqtt_string(request->body, "host", updated->mqtt_host, sizeof(updated->mqtt_host)) < 0
        || maybe_json_mqtt_string(request->body, "username", updated->mqtt_username, sizeof(updated->mqtt_username)) < 0
        || maybe_json_mqtt_string(request->body, "password", updated->mqtt_password, sizeof(updated->mqtt_password)) < 0
        || maybe_json_mqtt_string(request->body, "clientId", updated->mqtt_client_id, sizeof(updated->mqtt_client_id)) < 0
        || maybe_json_mqtt_string(request->body, "client_id", updated->mqtt_client_id, sizeof(updated->mqtt_client_id)) < 0
        || maybe_json_mqtt_string(request->body, "commandHost", updated->mqtt_command_host, sizeof(updated->mqtt_command_host)) < 0
        || maybe_json_mqtt_string(request->body, "command_host", updated->mqtt_command_host, sizeof(updated->mqtt_command_host)) < 0
        || maybe_json_mqtt_string(request->body, "commandTopic", updated->mqtt_command_topic, sizeof(updated->mqtt_command_topic)) < 0
        || maybe_json_mqtt_string(request->body, "eventTopic", updated->mqtt_event_topic, sizeof(updated->mqtt_event_topic)) < 0
        || maybe_json_mqtt_string(request->body, "jsonEventTopic", updated->mqtt_json_event_topic, sizeof(updated->mqtt_json_event_topic)) < 0
        || maybe_json_mqtt_string(request->body, "statusTopic", updated->mqtt_status_topic, sizeof(updated->mqtt_status_topic)) < 0
        || maybe_json_mqtt_string(request->body, "availabilityTopic", updated->mqtt_availability_topic, sizeof(updated->mqtt_availability_topic)) < 0
    ) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_mqtt_string\"}\n");
        MQTT_POST_RETURN();
    }
    port_result = json_optional_port(request->body, "port", &updated->mqtt_port);
    if (port_result < 0) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_mqtt_port\"}\n");
        MQTT_POST_RETURN();
    }
    port_result = json_optional_port(request->body, "commandPort", &updated->mqtt_command_port);
    if (port_result == 0) {
        port_result = json_optional_port(request->body, "command_port", &updated->mqtt_command_port);
    }
    if (port_result < 0) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_mqtt_command_port\"}\n");
        MQTT_POST_RETURN();
    }
    if (c300x_json_int_field(request->body, "keepaliveSeconds", &value) || c300x_json_int_field(request->body, "keepalive_seconds", &value)) {
        updated->mqtt_keepalive_seconds = value;
    }
    if (c300x_json_int_field(request->body, "reconnectInitialSeconds", &value) || c300x_json_int_field(request->body, "reconnect_initial_seconds", &value)) {
        updated->mqtt_reconnect_initial_seconds = value;
    }
    if (c300x_json_int_field(request->body, "reconnectMaxSeconds", &value) || c300x_json_int_field(request->body, "reconnect_max_seconds", &value)) {
        updated->mqtt_reconnect_max_seconds = value;
    }
    if (!mqtt_runtime_config_is_valid(updated, &validation_error)) {
        c300x_json_string(validation_error, validation_error_json, sizeof(validation_error_json));
        snprintf(body, sizeof(body), "{\"ok\":false,\"error\":%s}\n", validation_error_json);
        send_json(client_fd, 400, "Bad Request", body);
        MQTT_POST_RETURN();
    }
    /* Legacy files first: a failure on either side leaves the bridge that ran. */
    int legacy_off = updated->mqtt_enabled && legacy_mqtt_installed();
    if (legacy_off) {
        legacy_mqtt_link_rw();
        if (!legacy_mqtt_disable_patch(&legacy_changed)) {
            legacy_mqtt_link_ro();
            send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"legacy_mqtt_disable_failed\"}\n");
            MQTT_POST_RETURN();
        }
        legacy_mqtt_link_ro();
    }
    if (!c300x_config_persisted_equal(config, updated)) {
        int changed = 0;
        if (!c300x_save_mqtt_config(config, updated, error, sizeof(error), &changed)) {
            char error_json[C300X_JSON_QUOTED_LEN(C300X_MAX_ERROR_LEN)];
            if (legacy_changed) {
                legacy_mqtt_link_rw();
                (void)legacy_mqtt_enable_patch(&changed);
                legacy_mqtt_link_ro();
            }
            c300x_json_string(error, error_json, sizeof(error_json));
            snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"config_save_failed\",\"detail\":%s}\n", error_json);
            send_json(client_fd, 500, "Internal Server Error", body);
            MQTT_POST_RETURN();
        }
        *config = *updated;
        c300x_mqtt_close(&runtime->mqtt);
        c300x_mqtt_reset_retry(&runtime->mqtt);
        if (changed) {
            record_agent_write(config, runtime, "config", "mqtt");
        }
    }
    if (legacy_off) {
        legacy_mqtt_stop_processes();
        if (legacy_changed) {
            record_agent_write(config, runtime, "legacy_mqtt", "disable_for_native");
        }
    }
    free(updated);
    handle_mqtt_status(client_fd, config, runtime);
#undef MQTT_POST_RETURN
}
