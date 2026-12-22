#include "device_user_report.h"
#include "device_user_label.h"
#include "json_util.h"
#include "string_util.h"

#include <stdio.h>
#include <string.h>

void c300x_device_user_status_body(
    const struct c300x_device_routing_status *routing,
    char *qml_output,
    int qml_ok,
    const struct c300x_device_user_status *status,
    char *body,
    size_t body_len
)
{
    const struct c300x_device_routing_status routing_status = *routing;
    char qml_state[32] = "unknown";
    int qml_patched = 0;
    int qml_available = 0;
    char error_json[C300X_JSON_QUOTED_LEN(C300X_DEVICE_USER_ERROR_LEN)];
    char account_label_json[C300X_JSON_QUOTED_LEN(C300X_DEVICE_USER_LABEL_LEN)];
    char routing_state_json[C300X_JSON_QUOTED_LEN(C300X_DEVICE_ROUTING_STATE_LEN)];
    char routing_error_json[C300X_JSON_QUOTED_LEN(C300X_DEVICE_ROUTING_ERROR_LEN)];
    char qml_state_json[C300X_JSON_QUOTED_LEN(sizeof(qml_state))];

    if (qml_ok) {
        char *start = (char *)c300x_label_trim(qml_output);
        if (start[0] == '{') {
            qml_available = 1;
            c300x_json_string_field(start, "media_user_label_state", qml_state, sizeof(qml_state));
            if (qml_state[0] == '\0') {
                c300x_copy_string(qml_state, sizeof(qml_state), "unknown");
            }
            if (!c300x_json_bool_field(start, "media_user_label_patched", &qml_patched)) {
                qml_patched = 0;
            }
            if (qml_patched && !c300x_label_qt5_state_ok(start, 1)) {
                qml_patched = 0;
                c300x_copy_string(qml_state, sizeof(qml_state), "activation_unconfirmed");
            }
        }
    }
    c300x_json_string(status->error, error_json, sizeof(error_json));
    c300x_json_string(status->account_label, account_label_json, sizeof(account_label_json));
    c300x_json_string(routing_status.state, routing_state_json, sizeof(routing_state_json));
    c300x_json_string(routing_status.error, routing_error_json, sizeof(routing_error_json));
    c300x_json_string(qml_state, qml_state_json, sizeof(qml_state_json));
    snprintf(
        body,
        body_len,
        "{"
        "\"ok\":%s,"
        "\"status_available\":%s,"
        "\"supported\":%s,"
        "\"domain_present\":%s,"
        "\"device_user_present\":%s,"
        "\"homeassistant_user_present\":%s,"
        "\"accounts_homeassistant_present\":%s,"
        "\"route_int_homeassistant_present\":%s,"
        "\"route_ext_homeassistant_present\":%s,"
        "\"smartphone_ring_ha\":%s,\"smartphone_ring_ha_supported\":%s,"
        "\"route_conf_homeassistant_present\":%s,"
        "\"route_conf_is_symlink\":%s,"
        "\"writable_files_present\":%s,"
        "\"media_identity_available\":%s,"
        "\"routes_consistent\":%s,"
        "\"device_routing_supported\":%s,"
        "\"display_channel_state\":\"%s\",\"display_channel_reason\":\"%s\","
        "\"device_routing_applied\":%s,"
        "\"device_routing_current\":%s,"
        "\"device_routing_state\":%s,"
        "\"device_routing_error\":%s,"
        "\"media_user_label_available\":%s,"
        "\"media_user_label_applied\":%s,"
        "\"media_user_label_state\":%s,"
        "\"account_label\":%s,"
        "\"error\":%s"
        "}\n",
        status->status_available ? "true" : "false",
        status->status_available ? "true" : "false",
        status->supported ? "true" : "false",
        status->domain_present ? "true" : "false",
        status->device_user_present ? "true" : "false",
        status->homeassistant_user_present ? "true" : "false",
        status->accounts_homeassistant_present ? "true" : "false",
        status->route_int_homeassistant_present ? "true" : "false",
        status->route_ext_homeassistant_present ? "true" : "false",
        JSON_BOOL(status->smartphone_ring_ha), JSON_BOOL(status->smartphone_ring_ha_supported),
        status->route_conf_homeassistant_present ? "true" : "false",
        status->route_conf_is_symlink ? "true" : "false",
        status->writable_files_present ? "true" : "false",
        status->media_identity_available ? "true" : "false",
        status->routes_consistent ? "true" : "false",
        routing_status.supported ? "true" : "false",
        c300x_device_channel_state(&routing_status),
        routing_status.channel_skip_reason ? routing_status.channel_skip_reason : "not_supported",
        routing_status.patched ? "true" : "false",
        routing_status.running ? JSON_BOOL(routing_status.running > 0) : "null",
        routing_state_json,
        routing_error_json,
        qml_available ? "true" : "false",
        qml_patched ? "true" : "false",
        qml_state_json,
        account_label_json,
        error_json
    );
}
