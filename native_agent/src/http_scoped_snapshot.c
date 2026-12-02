#include "http_scoped_snapshot.h"

#include "http_auth.h"
#include "http_request.h"
#include "http_response.h"
#include "http_util.h"
#include "media_bridge.h"
#include "media_local_high.h"
#include "media_scoped.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void send_snapshot(int fd, unsigned char *body, size_t size, unsigned long generation)
{
    char header[256];
    int written = snprintf(header, sizeof(header),
        "HTTP/1.1 200 OK\r\nContent-Type: video/h264\r\nContent-Length: %zu\r\n"
        "Cache-Control: no-store\r\nX-C300X-Video-Generation: %lu\r\nConnection: close\r\n\r\n", size, generation);
    if (written > 0 && (size_t)written < sizeof(header) && c300x_http_write(fd, header, (size_t)written))
        (void)c300x_http_write(fd, (const char *)body, size);
    free(body);
}

static void ring_snapshot(int fd, const struct c300x_config *config)
{
    size_t size;
    unsigned long generation;
    bool unattributed;
    int ring_high;
    unsigned char *body = c300x_media_ring_high_snapshot(&size, &generation, &unattributed, &ring_high);
    /* A running ring answers from the choice it started with; a changed
     * setting applies to the next ring. */
    if (ring_high < 0 ? !c300x_local_high_ring_enabled(config) : !ring_high) {
        free(body);
        c300x_http_send_json(fd, 404, "Not Found", "{\"ok\":false,\"error\":\"ring_high_snapshot_disabled\"}\n");
        return;
    }
    if (body) send_snapshot(fd, body, size, generation);
    else c300x_http_send_json(fd, 409, "Conflict", unattributed
        ? "{\"ok\":false,\"error\":\"ring_high_snapshot_unattributed\"}\n"
        : "{\"ok\":false,\"error\":\"ring_high_snapshot_unavailable\"}\n");
}

int c300x_http_scoped_snapshot(int fd, const struct c300x_config *config, const struct request *request)
{
    static const char root[] = "/api/v1";
    static const char suffix[] = "/snapshot";
    const char *route = request->path + sizeof(root) - 1;
    size_t n = strlen(request->path), trim = sizeof(root) + sizeof(suffix) - 2;
    int ring = !strcmp(request->path, "/api/v1/video/doorbell/snapshot/high");
    if (strcmp(request->method, "GET") || (!ring && (n <= trim || strncmp(request->path, root, sizeof(root) - 1)
        || (strncmp(route, "/outdoor-units/", 15) && strncmp(route, "/cameras/", 9))
        || strcmp(request->path + n - sizeof(suffix) + 1, suffix)))) return 0;
    if (!api_bearer_authorized(config, request)) {
        send_response(fd, 401, "Unauthorized", "{\"ok\":false,\"error\":\"unauthorized\"}\n",
                      "WWW-Authenticate: Bearer\r\n");
        return 1;
    }
    if (ring) {
        ring_snapshot(fd, config);
        return 1;
    }

    char path[sizeof(((struct c300x_scoped_view *)0)->path)];
    char target[C300X_MEDIA_TARGET_LEN], dial[C300X_MEDIA_DEVADDR_LEN], where[C300X_MEDIA_DEVADDR_LEN];
    int fits = n - trim < sizeof(path);
    if (fits) snprintf(path, sizeof(path), "%.*s", (int)(n - trim), route);
    if (!fits || (!strncmp(path, "/cameras/", 9) && strncmp(path, "/cameras/tvcc_", 14))
        || !c300x_scoped_resolve(config, path, target, dial) || c300x_media_target_decode(target, where, sizeof(where)) < 0) {
        c300x_http_send_json(fd, 404, "Not Found", "{\"ok\":false,\"error\":\"scoped_snapshot_source_not_found\"}\n");
        return 1;
    }

    size_t size;
    unsigned long generation;
    unsigned char *body = c300x_media_scoped_snapshot(path, where, dial, &size, &generation);
    if (!body) {
        c300x_http_send_json(fd, 409, "Conflict", "{\"ok\":false,\"error\":\"scoped_snapshot_unavailable\"}\n");
        return 1;
    }
    send_snapshot(fd, body, size, generation);
    return 1;
}
