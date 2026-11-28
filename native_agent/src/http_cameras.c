#include "http_cameras.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "camera_catalog.h"
#include "media_bridge.h"
#include "http_util.h"
#include "json_util.h"
#include "string_util.h"
#include "video_control.h"
#include "video_rtsp.h"

#define PREFIX "/api/v1/cameras/"
#define SUFFIX "/actions/activate"
#define LIST_BYTES (C300X_ARCHIVE_MAX_ENTRIES * 640 + 64)

/* A view echo may omit the interface qualifier or arrive after BYE. It
 * cannot establish a door when the station also names a camera there. */
static int same_view_address(const char *a, const char *b)
{
    if (strcmp(a, b) == 0) return 1;
    size_t plain = strcspn(a, "#");
    return plain == strcspn(b, "#") && (!a[plain] || !b[plain]) && strncmp(a, b, plain) == 0;
}

static int known_entrance(const struct c300x_outdoor_units *units, const char *where)
{
    /* A plain echo can name a qualified entrance, but not choose between two. */
    int matches = 0;
    const int qualified = strchr(where, '#') != NULL;
    for (int i = 0; i < units->count; i++) {
        const struct c300x_outdoor_unit *unit = &units->items[i];
        if (strcmp(qualified ? unit->where : unit->action_where, where) == 0) matches++;
    }
    return matches == 1;
}

int c300x_camera_view_frame(void *ctx, const char *where)
{
    struct c300x_call_hub *hub = ctx;
    /* A station-side switch need not end our authenticated SIP dialog first. */
    if (hub->video && *hub->video) c300x_media_scoped_view_seen(where);
    char key[C300X_MEDIA_TARGET_LEN], target[C300X_MEDIA_DEVADDR_LEN];
    /* A view can arrive independently of HTTP, including during an archive rewrite. */
    int verified = c300x_camera_catalog_refresh(&hub->camera_catalog, 0);
    hub->camera_view = c300x_media_unit_selected(key, sizeof(key)) && strchr(key, '_')
        && c300x_media_target_decode(key, target, sizeof(target)) >= 0 && same_view_address(target, where);
    for (unsigned i = 0; i < hub->camera_catalog.count; i++) {
        if (same_view_address(hub->camera_catalog.items[i].where, where)) hub->camera_view = 1;
    }
    if (!verified && !known_entrance(&hub->units, where)) hub->camera_view = 1;
    return hub->camera_view;
}

static void list(int fd, const struct c300x_camera_catalog *catalog, int enabled)
{
    char *body = malloc(LIST_BYTES);
    size_t used = 0;
    int ok = body && c300x_appendf(body, LIST_BYTES, &used, "{\"ok\":true,\"items\":[");
    for (unsigned i = 0; ok && i < catalog->count; i++) {
        const struct c300x_camera_item *c = &catalog->items[i];
        char name[C300X_JSON_QUOTED_LEN(C300X_UNIT_NAME_LEN)];
        ok = c300x_appendf(body, LIST_BYTES, &used,
                "%s{\"id\":\"%s\",\"type\":\"%s\",\"where\":\"%s\",\"name\":%s,\"executable\":%s}",
                i ? "," : "", c->id, c->type, c->where, c300x_json_string(c->name, name, sizeof(name)),
                enabled && c300x_media_devaddr_valid(c->where) ? "true" : "false");
    }
    if (ok && c300x_appendf(body, LIST_BYTES, &used, "]}\n")) c300x_http_send_json(fd, 200, "OK", body);
    else c300x_http_send_json(fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"camera_list_failed\"}\n");
    free(body);
}

static void activate(int fd, const struct c300x_call_routes *routes, const struct request *request, const char *id)
{
    int audio = 1, done = 0;
    char body[128];
    const char *error = "";
    (void)c300x_json_bool_field(request->body, "audio", &audio);
    enum c300x_video_control_state state = c300x_video_control_run(routes->control, routes->video,
            C300X_VIDEO_CONTROL_ACTIVATE, audio, id, &done, &error);
    if (state == C300X_VIDEO_CONTROL_DEFERRED) return;
    if (state != C300X_VIDEO_CONTROL_DONE || !done) {
        c300x_http_send_json(fd, 409, "Conflict", "{\"ok\":false,\"error\":\"camera_activation_refused\"}\n");
        return;
    }
    snprintf(body, sizeof(body), "{\"ok\":true,\"source_id\":\"%s\"}\n", id);
    c300x_http_send_json(fd, 200, "OK", body);
}

int c300x_http_cameras(int fd, const struct c300x_call_routes *routes, const struct request *request)
{
    int get = strcmp(request->method, "GET") == 0 && strcmp(request->path, "/api/v1/cameras") == 0;
    size_t n = strlen(request->path);
    if (!get && (strcmp(request->method, "POST") != 0 || strncmp(request->path, PREFIX, sizeof(PREFIX)-1)
        || n <= sizeof(PREFIX)+sizeof(SUFFIX)-2 || strcmp(request->path+n-(sizeof(SUFFIX)-1), SUFFIX))) return 0;
    char id[C300X_MEDIA_TARGET_LEN] = "";
    if (!get) {
        size_t id_len = n - (sizeof(PREFIX)-1) - (sizeof(SUFFIX)-1);
        if (id_len < sizeof(id)) memcpy(id, request->path+sizeof(PREFIX)-1, id_len);
        /* A submitted job collects its result; queued jobs revalidate on their turn. */
        if (routes->control && routes->control->worker.owner_fd == fd
            && routes->control->job.op == C300X_VIDEO_CONTROL_ACTIVATE
            && strcmp(id, routes->control->job.where) == 0) {
            activate(fd, routes, request, id);
            return 1;
        }
    }
    static const struct c300x_camera_catalog empty;
    const struct c300x_camera_catalog *catalog = c300x_camera_catalog_refresh(&routes->hub->camera_catalog, 1)
        ? &routes->hub->camera_catalog : &empty;
    int enabled = routes->hub->config && routes->hub->config->video_enabled && routes->video
        && routes->control && c300x_camera_firmware_supported();
    if (get) {
        list(fd, catalog, enabled);
        return 1;
    }
    for (unsigned i = 0; i < catalog->count; i++) {
        if (strcmp(catalog->items[i].id, id)) continue;
        if (!enabled || !c300x_media_devaddr_valid(catalog->items[i].where)) {
            c300x_http_send_json(fd, 409, "Conflict", "{\"ok\":false,\"error\":\"camera_unsupported\"}\n");
        } else {
            struct c300x_video_status s;
            c300x_video_status(routes->video, &s);
            if (c300x_calls_current(&routes->hub->calls) || s.ring_call_active || s.ring_media_active
                || s.home_call_active || s.home_call_running || s.external_media_active || s.media_starting
                || s.bridge_media_active || s.call_active) {
                c300x_http_send_json(fd, 409, "Conflict", "{\"ok\":false,\"error\":\"media_session_active\"}\n");
            } else activate(fd, routes, request, id);
        }
        return 1;
    }
    c300x_http_send_json(fd, 404, "Not Found", "{\"ok\":false,\"error\":\"unknown_camera\"}\n");
    return 1;
}
