#include "media_bridge_state.h"
#include "media_sip_io.h"
#include "scoped_snapshot.h"
#include <errno.h>
#include <string.h>

void revoke_scoped_locked(media_bridge_t *b) {
    if (b->scoped_owner) {
        c300x_scoped_snapshot_clear(&b->scoped_snapshot);
        b->scoped_snapshot_path[0] = '\0';
        if (!b->relay_stop) b->media_generation++;
        b->relay_stop = true;
        b->source_id[0] = '\0';
        if (b->scoped_register_fd >= 0) shutdown(b->scoped_register_fd, SHUT_RDWR);
    }
    for (size_t i = 0; i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; ++i) {
        rtsp_client_slot_t *s = &b->rtsp_clients[i];
        /* With the view's own clients, those that joined it or the station path's view. */
        if (s->active && (s->source_bound || s->unit_view || s->view_guest) && s->fd >= 0) {
            s->parked = true;
            shutdown(s->fd, SHUT_RDWR);
        }
    }
}

static bool current_locked(media_bridge_t *b, unsigned long generation) {
    if (!b->running || !b->scoped_owner || b->media_generation != generation || b->relay_stop
        || b->scoped_call_busy || b->ring_call_active || b->home_call_started) return false;
    for (size_t i = 0; i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; ++i) {
        rtsp_client_slot_t *s = &b->rtsp_clients[i];
        if (!s->active || !s->source_bound || s->parked || s->video_id != b->scoped_owner) continue;
        char byte;
        ssize_t n = recv(s->fd, &byte, 1, MSG_PEEK | MSG_DONTWAIT);
        return n > 0 || (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK));
    }
    return false;
}

bool scoped_register(media_bridge_t *b, unsigned long generation, int fd, const char *request,
                     char *response, size_t response_len) {
    pthread_mutex_lock(&b->mutex);
    bool current = current_locked(b, generation);
    if (current) b->scoped_register_fd = fd;
    pthread_mutex_unlock(&b->mutex);
    if (!current) return false;
    bool ok = c300x_media_sip_send_all(fd, request, strlen(request)) > 0
        && c300x_media_sip_read_message(fd, response, response_len, 3000) > 0;
    pthread_mutex_lock(&b->mutex);
    b->scoped_register_fd = -1; /* Unpublish before the owner may close/reuse it. */
    pthread_mutex_unlock(&b->mutex);
    return ok;
}

bool scoped_invite(media_bridge_t *b, unsigned long generation, int fd, const char *request) {
    size_t n = strlen(request);
    pthread_mutex_lock(&b->mutex);
    /* Do not block ring admission on SIP writes. A short write cannot
     * complete an INVITE; the caller closes the incomplete TCP message. */
    bool sent = current_locked(b, generation)
        && send(fd, request, n, MSG_DONTWAIT | MSG_NOSIGNAL) == (ssize_t)n;
    pthread_mutex_unlock(&b->mutex);
    return sent;
}
