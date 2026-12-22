#include "http_settings.h"

#include "http_runtime.h"
#include "http_auth.h"
#include "https_client.h"
#include "json_util.h"
#include "string_util.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void handle_auth_config_get(
    int client_fd,
    const struct c300x_config *config,
    const struct request *request
)
{
    char listen_host[C300X_JSON_QUOTED_LEN(C300X_MAX_HOST_LEN)];
    char ui_listen_host[C300X_JSON_QUOTED_LEN(sizeof(C300X_UI_LISTEN_HOST))];
    char stair_address[C300X_JSON_QUOTED_LEN(C300X_MAX_ADDRESS_LEN)];
    char api_token_fingerprint[C300X_TOKEN_FINGERPRINT_LEN] = "";
    char maintenance_token_fingerprint[C300X_TOKEN_FINGERPRINT_LEN] = "";
    char api_token_fingerprint_json[C300X_JSON_QUOTED_LEN(C300X_TOKEN_FINGERPRINT_LEN)];
    char maintenance_token_fingerprint_json[C300X_JSON_QUOTED_LEN(C300X_TOKEN_FINGERPRINT_LEN)];
    char body[8192];

    c300x_json_string(config->listen_host, listen_host, sizeof(listen_host));
    c300x_json_string(C300X_UI_LISTEN_HOST, ui_listen_host, sizeof(ui_listen_host));
    c300x_json_string(config->stair_light_default_address, stair_address, sizeof(stair_address));
    if (config->api_token[0] != '\0') {
        fnv1a64_fingerprint(config->api_token, api_token_fingerprint, sizeof(api_token_fingerprint));
    }
    /* A short hash of the admin token is for the admin; the holder of the lower
     * API token could guess a short admin token from it offline. */
    if (config->maintenance_admin_token[0] != '\0' && config_admin_authorized(config, request)) {
        fnv1a64_fingerprint(
            config->maintenance_admin_token,
            maintenance_token_fingerprint,
            sizeof(maintenance_token_fingerprint)
        );
    }
    c300x_json_string(api_token_fingerprint, api_token_fingerprint_json, sizeof(api_token_fingerprint_json));
    c300x_json_string(
        maintenance_token_fingerprint,
        maintenance_token_fingerprint_json,
        sizeof(maintenance_token_fingerprint_json)
    );
    snprintf(
        body,
        sizeof(body),
        "{"
        "\"ok\":true,"
        "\"noAuth\":%s,"
        "\"no_auth\":%s,"
        "\"restart_required\":%s,"
        "\"https_callbacks_configured\":%s,"
        "\"api_token_configured\":%s,"
        "\"api_token_fingerprint\":%s,"
        "\"maintenance_token_configured\":%s,"
        "\"maintenance_token_fingerprint\":%s,"
        "\"maintenance_enabled\":%s,"
        "\"maintenance_no_auth_allowed\":%s,"
        "\"mdns_enabled\":%s,"
        "\"firewall_enabled\":%s,"
        "\"ipv6_firewall_enabled\":%s,"
        "\"listen_host\":%s,"
        "\"api_listen_host\":%s,"
        "\"ui_listen_host\":%s,"
        "\"api_port\":%u,"
        "\"ui_port\":%u,"
        "\"allow_lan\":%s,"
        "\"stair_light_default_address\":%s,"
        "\"video_enabled\":%s,"
        "\"display_bridge_enabled\":%s,"
        "\"events_enabled\":%s,"
        "\"memos_enabled\":%s,"
        "\"video_messages_enabled\":%s,"
        "\"system_metrics_enabled\":%s,"
        "\"activations_enabled\":%s,"
        "\"activations_auto_discover\":%s"
        "}\n",
        config->api_no_auth ? "true" : "false",
        config->api_no_auth ? "true" : "false",
        (config->restart_required || c300x_https_enabled() != config->https_callbacks_enabled) ? "true" : "false",
        config->https_callbacks_enabled ? "true" : "false",
        config->api_token[0] != '\0' ? "true" : "false",
        api_token_fingerprint_json,
        config->maintenance_admin_token[0] != '\0' ? "true" : "false",
        maintenance_token_fingerprint_json,
        config->maintenance_enabled ? "true" : "false",
        config->maintenance_no_auth_allowed ? "true" : "false",
        config->mdns_enabled ? "true" : "false",
        config->maintenance_firewall_enabled ? "true" : "false",
        config->maintenance_ipv6_firewall_enabled ? "true" : "false",
        listen_host,
        listen_host,
        ui_listen_host,
        config->api_port,
        config->ui_port,
        config->allow_lan ? "true" : "false",
        stair_address,
        config->video_enabled ? "true" : "false",
        config->display_bridge_enabled ? "true" : "false",
        config->events_enabled ? "true" : "false",
        config->memos_enabled ? "true" : "false",
        config->answering_machine_messages_enabled ? "true" : "false",
        config->system_metrics_enabled ? "true" : "false",
        config->activations_enabled ? "true" : "false",
        config->activations_auto_discover ? "true" : "false"
    );
    send_json(client_fd, 200, "OK", body);
}

int json_optional_port(const char *body, const char *field, uint16_t *out)
{
    int value = 0;
    if (!c300x_json_int_field(body, field, &value)) {
        const char *member;
        return c300x_json_find_member(body, body + strlen(body), field, &member) ? -1 : 0;
    }
    if (value < 1 || value > 65535) {
        return -1;
    }
    *out = (uint16_t)value;
    return 1;
}

static int maybe_json_string_field(
    const char *body,
    const char *first_name,
    const char *second_name,
    char *out,
    size_t out_len
)
{
    int result = c300x_json_string_field_checked(body, first_name, out, out_len);
    if (result >= 0 && out[0] == '\0' && second_name != NULL) {
        result = c300x_json_string_field_checked(body, second_name, out, out_len);
    }
    return result;
}

static int auth_config_requires_restart(
    const struct c300x_config *current,
    const struct c300x_config *updated
)
{
    return strcmp(current->listen_host, updated->listen_host) != 0
        || current->api_port != updated->api_port
        || current->ui_port != updated->ui_port
        || current->allow_lan != updated->allow_lan
        || current->display_bridge_enabled != updated->display_bridge_enabled
        || current->events_enabled != updated->events_enabled
        || current->video_enabled != updated->video_enabled
        || current->memos_enabled != updated->memos_enabled
        || current->answering_machine_messages_enabled != updated->answering_machine_messages_enabled
        || current->system_metrics_enabled != updated->system_metrics_enabled;
}

static int auth_config_activations_changed(
    const struct c300x_config *current,
    const struct c300x_config *updated
)
{
    return current->activations_enabled != updated->activations_enabled
        || current->activations_auto_discover != updated->activations_auto_discover
        || current->activations_count != updated->activations_count
        || memcmp(current->activations, updated->activations, sizeof(current->activations)) != 0;
}

static void copy_live_auth_config(
    struct c300x_config *live,
    const struct c300x_config *updated,
    int restart_required
)
{
    live->api_no_auth = updated->api_no_auth;
    snprintf(live->api_token, sizeof(live->api_token), "%s", updated->api_token);
    snprintf(live->api_file_token, sizeof(live->api_file_token), "%s", updated->api_file_token);
    live->api_token_from_env = updated->api_token_from_env;
    snprintf(live->maintenance_admin_token, sizeof(live->maintenance_admin_token), "%s", updated->maintenance_admin_token);
    live->maintenance_enabled = updated->maintenance_enabled;
    live->maintenance_no_auth_allowed = updated->maintenance_no_auth_allowed;
    live->maintenance_firewall_enabled = updated->maintenance_firewall_enabled;
    live->maintenance_ipv6_firewall_enabled = updated->maintenance_ipv6_firewall_enabled;
    live->mdns_enabled = updated->mdns_enabled;
    live->https_callbacks_enabled = updated->https_callbacks_enabled;
    snprintf(live->stair_light_default_address, sizeof(live->stair_light_default_address), "%s", updated->stair_light_default_address);
    live->restart_required = live->restart_required || restart_required;
}

void handle_auth_config_post(
    int client_fd,
    struct c300x_config *config,
    struct agent_runtime *runtime,
    const struct request *request
)
{
    struct c300x_config *baseline = NULL;
    struct c300x_config *updated = NULL;
    char api_token[C300X_MAX_TOKEN_LEN];
    char maintenance_token[C300X_MAX_TOKEN_LEN];
    char listen_host[C300X_MAX_HOST_LEN];
    char stair_address[C300X_MAX_ADDRESS_LEN];
    char activation_items_json[8192];
    char error[C300X_MAX_ERROR_LEN];
    int value = 0;
    int port_result = 0;
    int setup_complete = 0;
    int stair_given = 0;

#define AUTH_CONFIG_POST_RETURN() \
    do { \
        free(baseline); \
        free(updated); \
        return; \
    } while (0)

    if (!config_admin_authorized(config, request)) {
        send_maintenance_unauthorized(client_fd);
        return;
    }
    if (config_write_waits(runtime, client_fd)) return;
    baseline = calloc(1, sizeof(*baseline));
    updated = calloc(1, sizeof(*updated));
    if (baseline == NULL || updated == NULL) {
        send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"out_of_memory\"}\n");
        AUTH_CONFIG_POST_RETURN();
    }
    *baseline = *config;
    *updated = *config;
    if (config->restart_required && config->config_path[0] != '\0') {
        if (c300x_load_config(config->config_path, baseline, error, sizeof(error))) {
            *updated = *baseline;
        } else {
            *baseline = *config;
        }
    }

    if (c300x_json_bool_field(request->body, "noAuth", &value) || c300x_json_bool_field(request->body, "no_auth", &value)) {
        updated->api_no_auth = value;
    }
    if (maybe_json_string_field(request->body, "apiToken", "api_token", api_token, sizeof(api_token)) < 0
        || maybe_json_string_field(request->body, "maintenanceToken", "maintenance_token",
            maintenance_token, sizeof(maintenance_token)) < 0
        || maybe_json_string_field(request->body, "listenHost", "listen_host", listen_host, sizeof(listen_host)) < 0
        || (stair_given = c300x_json_string_field_checked(request->body, "stairLightDefaultAddress",
            stair_address, sizeof(stair_address))) < 0
        || maybe_json_string_field(request->body, "activationItemsJson", "activation_items_json",
            activation_items_json, sizeof(activation_items_json)) < 0) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_config_string\"}\n");
        AUTH_CONFIG_POST_RETURN();
    }
    if (api_token[0] != '\0') {
        snprintf(updated->api_token, sizeof(updated->api_token), "%s", api_token);
        snprintf(updated->api_file_token, sizeof(updated->api_file_token), "%s", api_token);
        updated->api_token_from_env = 0;
    }
    if (maintenance_token[0] != '\0') {
        snprintf(updated->maintenance_admin_token, sizeof(updated->maintenance_admin_token), "%s", maintenance_token);
    }
    if (listen_host[0] != '\0') {
        snprintf(updated->listen_host, sizeof(updated->listen_host), "%s", listen_host);
    }
    /* Given, it replaces the address; "" leaves the light at the station's own. */
    if (stair_given) {
        if (stair_address[0] != '\0' && !address_is_valid(stair_address)) {
            send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_stair_light_address\"}\n");
            AUTH_CONFIG_POST_RETURN();
        }
        snprintf(updated->stair_light_default_address, sizeof(updated->stair_light_default_address), "%s", stair_address);
    }
    port_result = json_optional_port(request->body, "apiPort", &updated->api_port);
    if (port_result == 0) {
        port_result = json_optional_port(request->body, "api_port", &updated->api_port);
    }
    if (port_result < 0) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_api_port\"}\n");
        AUTH_CONFIG_POST_RETURN();
    }
    port_result = json_optional_port(request->body, "uiPort", &updated->ui_port);
    if (port_result == 0) {
        port_result = json_optional_port(request->body, "ui_port", &updated->ui_port);
    }
    if (port_result < 0) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_ui_port\"}\n");
        AUTH_CONFIG_POST_RETURN();
    }
    if (c300x_json_bool_field(request->body, "allowLan", &value) || c300x_json_bool_field(request->body, "allow_lan", &value)) {
        updated->allow_lan = value;
    }
    if (c300x_json_bool_field(request->body, "videoEnabled", &value) || c300x_json_bool_field(request->body, "video_enabled", &value)) {
        updated->video_enabled = value;
    }
    if (c300x_json_bool_field(request->body, "displayBridgeEnabled", &value) || c300x_json_bool_field(request->body, "display_bridge_enabled", &value)) {
        updated->display_bridge_enabled = value;
    }
    if (c300x_json_bool_field(request->body, "eventsEnabled", &value) || c300x_json_bool_field(request->body, "events_enabled", &value)) {
        updated->events_enabled = value;
    }
    if (c300x_json_bool_field(request->body, "httpsCallbacksEnabled", &value)) {
        updated->https_callbacks_enabled = value;
    }
    if (c300x_json_bool_field(request->body, "memosEnabled", &value) || c300x_json_bool_field(request->body, "memos_enabled", &value)) {
        updated->memos_enabled = value;
    }
    if (c300x_json_bool_field(request->body, "videoMessagesEnabled", &value) || c300x_json_bool_field(request->body, "video_messages_enabled", &value)) {
        updated->answering_machine_messages_enabled = value;
    }
    if (c300x_json_bool_field(request->body, "systemMetricsEnabled", &value) || c300x_json_bool_field(request->body, "system_metrics_enabled", &value)) {
        updated->system_metrics_enabled = value;
    }
    if (
        c300x_json_bool_field(request->body, "activationsEnabled", &value)
        || c300x_json_bool_field(request->body, "activations_enabled", &value)
    ) {
        updated->activations_enabled = value;
        if (!value) {
            updated->activations_count = 0;
        }
    }
    if (
        c300x_json_bool_field(request->body, "activationsAutoDiscover", &value)
        || c300x_json_bool_field(request->body, "activations_auto_discover", &value)
    ) {
        updated->activations_auto_discover = value;
        if (value) {
            updated->activations_count = 0;
        }
    }
    if (activation_items_json[0] != '\0') {
        if (!c300x_config_set_activation_items_json(
            updated,
            activation_items_json,
            error,
            sizeof(error)
        )) {
            char error_json[C300X_JSON_QUOTED_LEN(C300X_MAX_ERROR_LEN)];
            char body[C300X_JSON_QUOTED_LEN(C300X_MAX_ERROR_LEN) + 96];
            c300x_json_string(error, error_json, sizeof(error_json));
            snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"invalid_activation_items\",\"detail\":%s}\n", error_json);
            send_json(client_fd, 400, "Bad Request", body);
            AUTH_CONFIG_POST_RETURN();
        }
    }
    if (c300x_json_bool_field(request->body, "maintenanceEnabled", &value) || c300x_json_bool_field(request->body, "maintenance_enabled", &value)) {
        updated->maintenance_enabled = value;
    }
    if (
        c300x_json_bool_field(request->body, "maintenanceNoAuthAllowed", &value)
        || c300x_json_bool_field(request->body, "maintenance_no_auth_allowed", &value)
    ) {
        updated->maintenance_no_auth_allowed = value;
    }
    if (c300x_json_bool_field(request->body, "mdnsEnabled", &value) || c300x_json_bool_field(request->body, "mdns_enabled", &value)) {
        updated->mdns_enabled = value;
    }
    if (c300x_json_bool_field(request->body, "firewallEnabled", &value) || c300x_json_bool_field(request->body, "firewall_enabled", &value)) {
        updated->maintenance_firewall_enabled = value;
    }
    if (
        c300x_json_bool_field(request->body, "ipv6FirewallEnabled", &value)
        || c300x_json_bool_field(request->body, "ipv6_firewall_enabled", &value)
    ) {
        updated->maintenance_ipv6_firewall_enabled = value;
    }
    if (c300x_json_bool_field(request->body, "setupComplete", &value) || c300x_json_bool_field(request->body, "setup_complete", &value)) {
        setup_complete = value;
    }
    if (setup_complete && updated->api_token[0] != '\0') {
        updated->api_no_auth = 0;
        updated->maintenance_no_auth_allowed = 0;
    }

    if (strcmp(updated->listen_host, "127.0.0.1") != 0 && !updated->allow_lan) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"lan_binding_requires_allow_lan\"}\n");
        AUTH_CONFIG_POST_RETURN();
    }
    {
        char listen_error[128];
        if (!c300x_config_listen_valid(updated, listen_error, sizeof(listen_error))) {
            send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_listen_settings\"}\n");
            AUTH_CONFIG_POST_RETURN();
        }
    }
    if (!updated->api_no_auth && updated->api_token[0] == '\0') {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"api_token_required\"}\n");
        AUTH_CONFIG_POST_RETURN();
    }
    if (
        updated->maintenance_enabled
        && (
            updated->maintenance_ssh_start_enabled
            || updated->maintenance_reboot_enabled
            || updated->maintenance_agent_remove_enabled
            || updated->maintenance_gui_reload_enabled
            || updated->maintenance_qml_patch_enabled
            || updated->maintenance_firewall_enabled
            || updated->maintenance_ipv6_firewall_enabled
        )
        && updated->maintenance_admin_token[0] == '\0'
        && !(updated->api_no_auth && updated->maintenance_no_auth_allowed)
    ) {
        send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"maintenance_token_required\"}\n");
        AUTH_CONFIG_POST_RETURN();
    }

    if (!c300x_config_persisted_equal(baseline, updated)) {
        int restart_required = config->restart_required
            || auth_config_requires_restart(config, updated);
        int activations_changed = auth_config_activations_changed(config, updated);
        int changed = 0;
        if (!c300x_save_config_if_changed(updated, error, sizeof(error), &changed)) {
            char error_json[C300X_JSON_QUOTED_LEN(C300X_MAX_ERROR_LEN)];
            char body[2048];
            c300x_json_string(error, error_json, sizeof(error_json));
            snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"config_save_failed\",\"detail\":%s}\n", error_json);
            send_json(client_fd, 500, "Internal Server Error", body);
            AUTH_CONFIG_POST_RETURN();
        }
        if (restart_required) {
            copy_live_auth_config(config, updated, restart_required);
        } else {
            *config = *updated;
        }
        if (!restart_required && activations_changed && runtime != NULL) {
            runtime->activation_discovery.loaded = 0;
        }
        if (changed) {
            record_agent_write(config, runtime, "config", "auth_config");
        }
    }
    handle_auth_config_get(client_fd, config, request);
    AUTH_CONFIG_POST_RETURN();
#undef AUTH_CONFIG_POST_RETURN
}
