#include "http_busy_tone.h"

#include "busy_tone.h"
#include "http_util.h"
#include "json_util.h"

#include <stdio.h>
#include <string.h>

static void send_status(int fd)
{
    char body[96];

    snprintf(body, sizeof(body), "{\"ok\":true,\"supported\":%s,\"soft\":%s}\n",
        c300x_busy_tone_supported() ? "true" : "false", c300x_busy_tone_soft() ? "true" : "false");
    c300x_http_send_json(fd, 200, "OK", body);
}

static void send_error(int fd, const char *code)
{
    static const char *const conflicts[] = {
        "busy_tone_unsupported", "device_identity_mismatch", "overlay_held", "overlay_takeover_pending",
    };
    char body[96];
    int status = strcmp(code, "busy_tone_missing") == 0 ? 404 : 500;

    for (size_t i = 0; i < sizeof(conflicts) / sizeof(conflicts[0]); i++) {
        if (strcmp(code, conflicts[i]) == 0) {
            status = 409;
        }
    }
    snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"%s\"}\n", code);
    c300x_http_send_json(fd, status,
        status == 404 ? "Not Found" : status == 409 ? "Conflict" : "Internal Server Error", body);
}

int c300x_http_busy_tone_route(int fd, const struct request *request)
{
    char error[48] = "";
    int soft;

    if (strcmp(request->path, "/api/v1/station/busy-tone") != 0) return 0;
    if (strcmp(request->method, "GET") == 0) {
        send_status(fd);
    } else if (strcmp(request->method, "POST") != 0) {
        c300x_http_send_json(fd, 405, "Method Not Allowed", "{\"ok\":false,\"error\":\"method_not_allowed\"}\n");
    } else if (!c300x_json_bool_field(request->body, "soft", &soft)) {
        c300x_http_send_json(fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_soft\"}\n");
    } else if (!c300x_busy_tone_set(soft, error, sizeof(error))) {
        send_error(fd, error[0] != '\0' ? error : "busy_tone_failed");
    } else {
        send_status(fd);
    }
    return 1;
}
