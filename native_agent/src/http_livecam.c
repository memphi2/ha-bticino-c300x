#include "http_livecam.h"
#include "dashboard_touch.h"
#include "http_auth.h"
#include "http_util.h"
#include "json_util.h"

#include <stdio.h>
#include <string.h>

#define ROOT "/api/v1/display/live-cameras"
#define UI "/ui/livecam/"

static int refuse(int fd, int status, const char *reason, const char *error)
{
    char body[96];
    snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"%s\"}\n", error);
    c300x_http_send_json(fd, status, reason, body);
    return 1;
}

static int refuse_error(int fd, const char *error)
{
    char name[64];

    snprintf(name, sizeof(name), "livecam_%s", error);
    if (strncmp(error, "invalid_", 8) == 0) {
        return refuse(fd, 400, "Bad Request", name);
    }
    if (strcmp(error, "unknown_camera") == 0) {
        return refuse(fd, 404, "Not Found", name);
    }
    return strcmp(error, "unsupported") == 0 || strcmp(error, "device_busy") == 0 || strcmp(error, "full") == 0
        ? refuse(fd, 409, "Conflict", name) : refuse(fd, 502, "Bad Gateway", name);
}

/* The cameras by name only: their addresses may hold a password. */
static int reply(const struct c300x_livecam *livecam, int fd)
{
    static const char *const states[] = {"idle", "starting", "playing"};
    char body[448 + C300X_LIVECAM_CAMERAS * (C300X_JSON_QUOTED_LEN(C300X_LIVECAM_ID_LEN) + 1)];
    char text[C300X_JSON_QUOTED_LEN(C300X_LIVECAM_ID_LEN)], player[192];
    int idle = livecam->state == C300X_LIVECAM_IDLE;
    size_t used = (size_t)snprintf(body, sizeof(body),
        "{\"ok\":true,\"supported\":%s,\"state\":\"%s\",\"camera\":%s,\"plane\":%s,\"result\":\"%s\","
        "\"player\":%s,\"max_cameras\":%d,\"cameras\":[",
        c300x_livecam_supported(livecam) ? "true" : "false", states[livecam->state],
        idle ? "null" : c300x_json_string(livecam->camera, text, sizeof(text)),
        idle ? "null" : livecam->alpha ? "\"alpha\"" : "\"page\"", livecam->result,
        (c300x_livecam_feed_json(&livecam->player, player, sizeof(player)), player), C300X_LIVECAM_CAMERAS);
    const char *comma = "";

    for (int i = 0; i < C300X_LIVECAM_CAMERAS; i++) {
        if (livecam->cameras[i].id[0] != '\0' && used < sizeof(body)) {
            used += (size_t)snprintf(body + used, sizeof(body) - used, "%s%s", comma,
                c300x_json_string(livecam->cameras[i].id, text, sizeof(text)));
            comma = ",";
        }
    }
    if (used + 4 >= sizeof(body)) {
        return refuse(fd, 500, "Internal Server Error", "response_too_large");
    }
    memcpy(body + used, "]}\n", 4);
    c300x_http_send_json(fd, 200, "OK", body);
    return 1;
}

void c300x_http_livecam_capability(const struct c300x_livecam *livecam, char *out, size_t out_len)
{
    int len = snprintf(out, out_len, ",\"display\":{\"live_camera\":%s}",
        c300x_livecam_supported(livecam) ? "true" : "false");

    /* Whole or not at all: half a member would break the document. */
    if (len < 0 || (size_t)len >= out_len) {
        out[0] = '\0';
    }
}

int c300x_http_livecam_route(struct c300x_livecam *livecam, int fd, const struct request *request)
{
    const char *action = &request->path[sizeof(ROOT) - 1];
    const char *error = "";
    char id[C300X_LIVECAM_ID_LEN], url[C300X_LIVECAM_URL_LEN];

    if (strncmp(request->path, ROOT, sizeof(ROOT) - 1) != 0 || (action[0] != '\0' && action[0] != '/')) {
        return 0;
    }
    if (action[0] == '\0' && strcmp(request->method, "GET") == 0) {
        return reply(livecam, fd);
    }
    if (strcmp(request->method, "POST") != 0) {
        return 0;
    }
    if (!c300x_livecam_supported(livecam)) {
        return refuse_error(fd, "unsupported");
    }
    if (strcmp(action, "/actions/stop") == 0) {
        c300x_livecam_stop(livecam, "stopped");
        return reply(livecam, fd);
    }
    if (action[0] != '\0') {
        return 0;
    }
    if (c300x_json_string_field_checked(request->body, "id", id, sizeof(id)) != 1) {
        return refuse_error(fd, "invalid_id");
    }
    if (c300x_json_string_field_checked(request->body, "url", url, sizeof(url)) != 1) {
        return refuse_error(fd, "invalid_url");
    }
    return c300x_livecam_set_camera(livecam, id, url, &error) ? reply(livecam, fd) : refuse_error(fd, error);
}

int c300x_http_livecam_ui(struct c300x_livecam *livecam, int fd, const struct request *request, int loopback)
{
    const char *action = &request->path[sizeof(UI) - 1];
    const char *error = "";
    char id[C300X_LIVECAM_ID_LEN], plane[8], header[3], view[sizeof(livecam->touch_view)];

    if (strncmp(request->path, UI, sizeof(UI) - 1) != 0) {
        return 0;
    }
    if (!loopback) {
        return refuse(fd, 403, "Forbidden", "loopback_required");
    }
    if (strcmp(request->method, "GET") == 0 && strcmp(action, "status") == 0) {
        return reply(livecam, fd);
    }
    if (strcmp(request->method, "POST") != 0) {
        return refuse(fd, 405, "Method Not Allowed", "method_not_allowed");
    }
    /* A page in a browser on the station cannot send this header to another origin. */
    if (header_value(request, "origin", header, sizeof(header))
        || !header_value(request, "x-c300x-ui", header, sizeof(header)) || strcmp(header, "1") != 0) {
        return refuse(fd, 403, "Forbidden", "ui_header_required");
    }
    if (!c300x_dashboard_touch_control(livecam, request, !strcmp(action, "start"), view))
        return refuse(fd, 409, "Conflict", "livecam_replaced");
    if (strcmp(action, "keepalive") == 0) {
        c300x_livecam_keep_alive(livecam);
        return reply(livecam, fd);
    }
    if (strcmp(action, "stop") == 0) {
        c300x_livecam_stop(livecam, "stopped");
        return reply(livecam, fd);
    }
    if (strcmp(action, "start") != 0) {
        return refuse(fd, 404, "Not Found", "not_found");
    }
    if (c300x_json_string_field_checked(request->body, "id", id, sizeof(id)) != 1) {
        return refuse_error(fd, "invalid_id");
    }
    /* Without the field the agent makes the video visible itself. */
    int alpha = c300x_json_string_field_checked(request->body, "plane", plane, sizeof(plane)) == 0
        || strcmp(plane, "alpha") == 0;
    if (!alpha && strcmp(plane, "page") != 0) {
        return refuse_error(fd, "invalid_plane");
    }
    if (!c300x_livecam_start(livecam, id, alpha, &error)) return refuse_error(fd, error);
    if (!alpha && !strcmp(id, "ha_dashboard")) strcpy(livecam->touch_view, view);
    return reply(livecam, fd);
}
