#ifndef C300X_MEDIA_RING_PREVIEW_H
#define C300X_MEDIA_RING_PREVIEW_H

#include <stdio.h>
#include <string.h>
#include <sys/socket.h>

#include "media_bridge_state.h"

#define RING_PREVIEW_PREFIX "/ring-preview/"

/* The hub publishes only a confirmed caller of the current SIP ring; the
 * same SIP dialog cannot safely be rebound to a later press. */
static inline void c300x_ring_preview_publish(media_bridge_t *b, const char *id, const char *unit)
{
    char path[sizeof(b->ring_preview_path)] = "";
    if (id && unit && !b->ring_preview_revoked && b->ring_call_active && b->ring_media_active && !b->ring_answer_requested
        && !b->ring_answered && !b->ring_call_stop)
        snprintf(path, sizeof(path), RING_PREVIEW_PREFIX "%s/%s", id, unit);
    if (!strcmp(path, b->ring_preview_path)) return;
    if (b->ring_preview_path[0]) {
        b->ring_preview_revoked = true;
        path[0] = '\0';
    }
    strcpy(b->ring_preview_path, path);
    for (size_t i = 0; i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; ++i) {
        rtsp_client_slot_t *slot = &b->rtsp_clients[i];
        if (slot->active && slot->ring_preview) {
            slot->parked = true;
            shutdown(slot->fd, SHUT_RDWR);
        }
    }
}

static inline const char *c300x_ring_preview_path(const char *uri)
{
    const char *path = !strncmp(uri, "rtsp://", 7) ? strchr(uri + 7, '/') : uri;
    return path && !strncmp(path, "/ring-preview", sizeof("/ring-preview") - 1) ? path : NULL;
}

static inline bool c300x_ring_preview_matches(media_bridge_t *b, const char *path, const char *method)
{
    size_t len = strlen(b->ring_preview_path);
    if (!len || !b->ring_media_active || b->ring_call_stop || b->ring_answered || b->ring_answer_requested
        || strncmp(path, b->ring_preview_path, len)) return false;
    const char *suffix = path + len;
    if (!*suffix) return true;
    if (!strcmp(method, "SETUP")) return !strcmp(suffix, "/streamid=1");
    /* Clients can use the advertised Content-Base for aggregate commands. */
    return !strcmp(suffix, "/") && (!strcmp(method, "PLAY") || !strcmp(method, "TEARDOWN")
        || !strcmp(method, "GET_PARAMETER"));
}

#endif
