#ifndef C300X_MEDIA_RING_PREVIEW_H
#define C300X_MEDIA_RING_PREVIEW_H

#include <stdio.h>
#include <string.h>
#include <sys/socket.h>

#include "media_bridge_state.h"
#include "time_util.h"

#define RING_PREVIEW_PREFIX "/ring-preview/"
#define RING_PREVIEW_TEARDOWN_MS 5000LL

/* The station's video, then a silent PCMU track (media_ring_silence.h) for
 * players that need an audio track; a client sets up the tracks it wants. */
#define C300X_RING_PREVIEW_SDP \
    "v=0\r\n" \
    "o=- 0 0 IN IP4 127.0.0.1\r\n" \
    "s=BTicino Doorbell\r\n" \
    "c=IN IP4 0.0.0.0\r\n" \
    "t=0 0\r\n" \
    "m=video 0 RTP/AVP 96\r\n" \
    "a=rtpmap:96 H264/90000\r\n" \
    "a=fmtp:96 profile-level-id=42801F;packetization-mode=1\r\n" \
    "a=rtcp-fb:* trr-int 5000\r\n" \
    "a=rtcp-fb:* ccm tmmbr\r\n" \
    "a=rtcp-fb:96 nack pli\r\n" \
    "a=rtcp-fb:96 ccm fir\r\n" \
    "a=control:streamid=1\r\n" \
    "m=audio 0 RTP/AVP 0\r\n" \
    "a=rtpmap:0 PCMU/8000\r\n" \
    "a=control:streamid=0\r\n"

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
            c300x_rtsp_writer_retire(slot->writer, c300x_monotonic_ms() + RING_PREVIEW_TEARDOWN_MS);
        }
    }
}

/* The entrance preview's clients that still play: the answer retires them,
 * and a client of the answered call takes a retired one's place. */
static inline int c300x_ring_preview_clients(const media_bridge_t *b)
{
    int count = 0;
    for (size_t i = 0; i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; ++i) {
        const rtsp_client_slot_t *slot = &b->rtsp_clients[i];
        count += slot->active && slot->fd >= 0 && !slot->parked && slot->ring_preview;
    }
    return count;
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
    if (!strcmp(method, "SETUP")) return !strcmp(suffix, "/streamid=1") || !strcmp(suffix, "/streamid=0");
    if (!*suffix) return true;
    /* Clients can use the advertised Content-Base for aggregate commands. */
    return !strcmp(suffix, "/") && (!strcmp(method, "PLAY") || !strcmp(method, "TEARDOWN")
        || !strcmp(method, "GET_PARAMETER"));
}

static inline bool c300x_ring_preview_request_locked(media_bridge_t *b, const char *path, const char *method,
    struct c300x_rtsp_writer *writer, bool attached, bool unbound)
{
    if (!path) return false;
    if (c300x_rtsp_writer_retired(writer)) {
        return attached && (!strcmp(method, "TEARDOWN") || !strcmp(method, "GET_PARAMETER"));
    }
    return c300x_ring_preview_matches(b, path, method) && (attached || (unbound && !strcmp(method, "DESCRIBE")));
}

static inline void c300x_rtsp_shutdown_except_retiring(media_bridge_t *b)
{
    /* Media is stopped immediately, but an already-retired client may still send TEARDOWN. */
    for (size_t c = 0; c < RTSP_CONNECTION_LIMIT; ++c) {
        int fd = b->rtsp_connection_fds[c] - 1;
        if (fd < 0) continue;
        bool retiring = false;
        for (size_t i = 0; i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; ++i) {
            const rtsp_client_slot_t *slot = &b->rtsp_clients[i];
            if (slot->active && slot->fd == fd && c300x_rtsp_writer_retired(slot->writer)) {
                retiring = true;
                break;
            }
        }
        if (!retiring) shutdown(fd, SHUT_RDWR);
    }
}

#endif
