#include "http_panel.h"
#include "http_auth.h"
#include "http_util.h"
#include "json_util.h"
#include "panel_access.h"
#include "panel_upload.h"

#include <stdio.h>
#include <string.h>

#define API "/api/v1/panel"
#define UI "/ui/panel/"

static int send_error(int fd, int status, const char *reason, const char *error)
{
    char body[96];

    snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"%s\"}\n", error);
    c300x_http_send_json(fd, status, reason, body);
    return 1;
}

static int not_allowed(int fd)
{
    return send_error(fd, 405, "Method Not Allowed", "method_not_allowed");
}

static void sha_json(struct c300x_panel *panel, char out[68])
{
    const char *sha = c300x_panel_binary(&panel->upload);

    snprintf(out, 68, "%s%s%s", sha != NULL ? "\"" : "", sha != NULL ? sha : "null", sha != NULL ? "\"" : "");
}

/* Facts only: no path, no address, no token. */
static int status(struct c300x_livecam *livecam, int fd)
{
    struct c300x_panel *panel = &livecam->panel;
    char body[256], sha[68], last[16] = "null";

    sha_json(panel, sha);
    if (panel->last_exit >= 0) snprintf(last, sizeof(last), "%d", panel->last_exit);
    snprintf(body, sizeof(body),
        "{\"ok\":true,\"supported\":%s,\"enabled\":%s,\"state\":\"%s\",\"sha256\":%s,\"last_exit\":%s}\n",
        c300x_panel_supported(livecam) ? "true" : "false", panel->enabled ? "true" : "false",
        c300x_panel_state_name(panel), sha, last);
    c300x_http_send_json(fd, 200, "OK", body);
    return 1;
}

static int session(struct c300x_livecam *livecam, int fd, const struct request *request)
{
    char sha[66];
    const char *error;

    if (!c300x_panel_upgrade(request, "c300x-panel")) {
        return send_error(fd, 400, "Bad Request", "panel_upgrade_required");
    }
    if (!header_value(request, "x-c300x-panel-sha256", sha, sizeof(sha)) || !c300x_panel_normalize_sha256(sha)) {
        return send_error(fd, 400, "Bad Request", "panel_invalid_sha256");
    }
    error = !strcmp(request->path, API "/resume") ? c300x_panel_resume(livecam, fd, sha)
        : c300x_panel_start(livecam, fd, sha);
    if (error == NULL) return 1;
    return strcmp(error, "panel_plane_failed") == 0 || strcmp(error, "panel_send_failed") == 0
        ? send_error(fd, 500, "Internal Server Error", error) : send_error(fd, 409, "Conflict", error);
}

int c300x_http_panel_route(struct c300x_livecam *livecam, int fd, const struct request *request)
{
    struct c300x_panel *panel = &livecam->panel;
    const char *action = &request->path[sizeof(API) - 1];
    int get = strcmp(request->method, "GET") == 0, enabled;
    char sha[68], body[112];

    if (strncmp(request->path, API, sizeof(API) - 1) != 0 || (action[0] != '\0' && action[0] != '/')) {
        return 0;
    }
    if (action[0] == '\0') {
        return get ? status(livecam, fd) : not_allowed(fd);
    }
    if (!c300x_panel_bearer(livecam, fd, request)) return 1;
    if (strcmp(action, "/binary") == 0 && get) {
        sha_json(panel, sha);
        snprintf(body, sizeof(body), "{\"ok\":true,\"sha256\":%s}\n", sha);
        c300x_http_send_json(fd, 200, "OK", body);
        return 1;
    }
    if (strcmp(action, "/binary") == 0 && strcmp(request->method, "PUT") == 0) {
        if (!c300x_panel_supported(livecam)) return send_error(fd, 409, "Conflict", "panel_unsupported");
        return c300x_panel_upload_start(&panel->upload, fd, request) != 0;
    }
    if (strcmp(action, "/config") == 0 && strcmp(request->method, "POST") == 0) {
        if (c300x_json_bool_field(request->body, "enabled", &enabled) != 1) {
            return send_error(fd, 400, "Bad Request", "panel_invalid_config");
        }
        panel->enabled = enabled;
        if (!enabled) c300x_panel_preempt(panel);
        return status(livecam, fd);
    }
    if (!strcmp(action, "/resume")) return get ? session(livecam, fd, request) : not_allowed(fd);
    if (strcmp(action, "/session") == 0 && get) {
        return session(livecam, fd, request);
    }
    if (strcmp(action, "/binary") == 0 || strcmp(action, "/config") == 0 || strcmp(action, "/session") == 0) {
        return not_allowed(fd);
    }
    return send_error(fd, 404, "Not Found", "not_found");
}

int c300x_http_panel_ui(struct c300x_livecam *livecam, int fd, const struct request *request, int loopback)
{
    const char *action = &request->path[sizeof(UI) - 1];
    char header[16];
    int display, alarm;

    if (strncmp(request->path, UI, sizeof(UI) - 1) != 0) {
        return 0;
    }
    if (!loopback) {
        return send_error(fd, 403, "Forbidden", "loopback_required");
    }
    if (strcmp(action, "state") == 0) {
        char body[40];
        if (strcmp(request->method, "GET") != 0) return not_allowed(fd);
        snprintf(body, sizeof(body), "{\"state\":\"%s\"}\n", livecam->panel.sleep_until_ms ? "sleep" :
                 c300x_panel_offline(&livecam->panel) ? "active" :
                 c300x_panel_state_name(&livecam->panel));
        c300x_http_send_json(fd, 200, "OK", body);
        return 1;
    }
    alarm = strcmp(action, "alarm") == 0;
    if (!alarm && strcmp(action, "open") != 0 && strcmp(action, "camera") != 0) {
        return send_error(fd, 404, "Not Found", "not_found");
    }
    if (strcmp(request->method, "POST") != 0) {
        return not_allowed(fd);
    }
    /* Only the station's own GUI: a page in a browser cannot send these
     * headers to another origin. The display pages and the alert channel
     * each have their own. */
    display = !header_value(request, "origin", header, sizeof(header))
        && ((header_value(request, "x-c300x-ui", header, sizeof(header)) && strcmp(header, "1") == 0)
            || (header_value(request, "x-c300x-gui", header, sizeof(header)) && strcmp(header, "alerts-v1") == 0));
    if (!display) {
        return send_error(fd, 403, "Forbidden", "ui_header_required");
    }
    if (strcmp(action, "camera") == 0) {
        c300x_panel_preempt(&livecam->panel);
        c300x_http_send_json(fd, 202, "Accepted", "{\"ok\":true}\n");
    } else if (c300x_panel_request(livecam, alarm)) {
        char *theme = livecam->panel.theme;
        if (!header_value(request, "x-c300x-theme", theme, sizeof(livecam->panel.theme))
            || theme[strspn(theme, "abcdefghijklmnopqrstuvwxyz")] != '\0') theme[0] = '\0';
        c300x_http_send_json(fd, 202, "Accepted", "{\"state\":\"requested\"}\n");
    } else {
        c300x_http_send_json(fd, 409, "Conflict", "{\"state\":\"unavailable\"}\n");
    }
    return 1;
}
