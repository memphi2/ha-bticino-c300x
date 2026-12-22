#include "http_device_user.h"
#include "device_routing.h"
#include "http_util.h"
#include "json_util.h"

#include <stdio.h>
#include <string.h>

int c300x_http_display_channel_route(struct c300x_http_maintenance *owner, int fd,
    const struct c300x_config *config, const struct request *request)
{
    if (strcmp(request->path, "/api/v1/maintenance/display-channel")) return 0;
    int post = !strcmp(request->method, "POST");
    if (!post && strcmp(request->method, "GET")) return 0;
    if (!maintenance_authorized(config, request)) {
        c300x_http_send_json(fd, 403, "Forbidden", "{\"ok\":false,\"error\":\"maintenance_unauthorized\"}\n");
        return 1;
    }
    if (c300x_http_maintenance_busy(owner)) {
        c300x_http_send_json(fd, 409, "Conflict", "{\"ok\":false,\"error\":\"maintenance_busy\"}\n");
        return 1;
    }
    struct c300x_device_routing_status state;
    char body[256];
    int changed = 0;
    (void)c300x_device_routing_read_status(&state);
    if (post) {
        int enabled;
        if (!confirm_matches(request, "set_display_channel")
            || !c300x_json_bool_field(request->body, "enabled", &enabled)) {
            c300x_http_send_json(fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_request\"}\n");
            return 1;
        }
        char reason[128] = "";
        changed = enabled != state.channel_enabled;
        if (!c300x_device_channel_set(enabled, &state, reason, sizeof(reason))) {
            const char *why = !strcmp(reason, "not_supported") ? "not_supported"
                : !strcmp(reason, "anchor_mismatch") ? "anchor_mismatch" : "not_applied";
            snprintf(body, sizeof(body), "{\"ok\":false,\"state\":\"skipped\",\"error\":\"%s\"}\n", why);
            c300x_http_send_json(fd, 409, "Conflict", body);
            return 1;
        }
        if (changed) owner->record_write(owner->write_context, "display_channel", "set_display_channel");
    }
    snprintf(body, sizeof(body), "{\"ok\":true,\"supported\":%s,\"enabled\":%s,\"changed\":%s,"
        "\"state\":\"%s\",\"reason\":\"%s\"}\n", state.channel_supported ? "true" : "false",
        state.channel_enabled ? "true" : "false", changed ? "true" : "false",
        c300x_device_channel_state(&state), state.channel_skip_reason);
    c300x_http_send_json(fd, 200, "OK", body);
    return 1;
}
