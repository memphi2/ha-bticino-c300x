#include "media_bridge_state.h"
#include "media_audio.h"
#include "media_gop_cache.h"
#include "media_local_high.h"
#include "media_scoped.h"
#include "scoped_snapshot.h"
#include "time_util.h"
#include <errno.h>
#include <stdio.h>
#include <string.h>

static bool snapshot_supported_path(const char *path) {
    return !strncmp(path, "/outdoor-units/", 15) || !strncmp(path, "/cameras/tvcc_", 14);
}

void ring_high_call_state_locked(media_bridge_t *b, const char *id, unsigned int press) {
    const char *next = id ? id : "";
    if (b->ring_call_active && !b->ring_high_snapshot_revoked
        && (press > 1 || (b->ring_high_call_id[0]
            && (strcmp(b->ring_high_call_id, next) || b->ring_high_press != press)))) {
        /* High RTP has no press identity. A fresh IDR from this dialog cannot prove a new entrance. */
        b->ring_high_snapshot_revoked = true;
        c300x_scoped_snapshot_clear(&b->ring_high_snapshot);
    }
    snprintf(b->ring_high_call_id, sizeof(b->ring_high_call_id), "%s", next);
    b->ring_high_press = press;
}

unsigned char *ring_high_snapshot_copy(media_bridge_t *b, size_t *len, unsigned long *generation,
                                       bool *unattributed, int *ring_high) {
    unsigned char *copy = NULL;
    pthread_mutex_lock(&b->mutex);
    *unattributed = b->ring_high_press > 1 || b->ring_high_snapshot_revoked;
    bool running = b->ring_call_active && !b->ring_call_stop && b->ring_media_active && !b->ring_stop;
    *ring_high = running && b->ring_high_choice ? b->ring_high_choice == 2 : -1;
    if (running && b->ring_high_choice == 2 && b->ring_high_press == 1 && !*unattributed) {
        copy = c300x_scoped_snapshot_copy(b->ring_high_snapshot, c300x_monotonic_ms(), len);
        if (copy) *generation = b->picture_session;
    }
    pthread_mutex_unlock(&b->mutex);
    return copy;
}

void ring_high_snapshot_feed_locked(media_bridge_t *b, const unsigned char *packet, size_t len) {
    size_t offset;
    if (b->ring_high_press == 1 && !b->ring_high_snapshot_revoked
        && c300x_rtp_payload_offset(packet, len, &offset))
        c300x_scoped_snapshot_feed(&b->ring_high_snapshot, packet, len, offset,
            packet[1] & 128 ? c300x_monotonic_ms() : 0);
}

void ring_high_snapshot_clear(media_bridge_t *b) {
    pthread_mutex_lock(&b->mutex);
    c300x_scoped_snapshot_clear(&b->ring_high_snapshot);
    b->ring_high_choice = 0;
    pthread_mutex_unlock(&b->mutex);
}

static bool admitted(const media_bridge_t *b, unsigned long owner, unsigned long generation) {
    return owner && b->scoped_owner == owner && b->media_generation == generation
        && !b->relay_stop && !b->sip_stop && !b->ondemand_media_stop
        && !b->ring_call_active && !b->home_call_started;
}

bool scoped_talk_locked(const media_bridge_t *b, unsigned long owner, unsigned long generation) {
    return !owner || (admitted(b, owner, generation) && c300x_scoped_talk_path(b->scoped_snapshot_path));
}

unsigned char *scoped_snapshot_copy(media_bridge_t *b, const char *path, const char *where, const char *dial,
                                     size_t *len, unsigned long *generation) {
    unsigned char *copy = NULL;
    pthread_mutex_lock(&b->mutex);
    if (b->media_active && admitted(b, b->scoped_owner, b->scoped_snapshot_generation)
        && !strcmp(path, b->scoped_snapshot_path) && !strcmp(where, b->scoped_where)
        && !strcmp(dial, b->scoped_unit_dial)) {
        for (size_t i = 0; i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; ++i) {
            const rtsp_client_slot_t *s = &b->rtsp_clients[i];
            if (s->active && !s->parked && s->played && s->source_bound && s->video_id == b->scoped_owner) {
                char byte;
                ssize_t n = recv(s->fd, &byte, 1, MSG_PEEK | MSG_DONTWAIT);
                if (n == 0 || (n < 0 && errno != EAGAIN && errno != EWOULDBLOCK)) break;
                copy = c300x_scoped_snapshot_copy(b->scoped_snapshot, c300x_monotonic_ms(), len);
                if (copy) *generation = b->scoped_owner;
                break;
            }
        }
    }
    pthread_mutex_unlock(&b->mutex);
    return copy;
}

void scoped_audio_packet(media_bridge_t *b, unsigned long owner, unsigned long generation,
                         const unsigned char *packet, size_t len) {
    rtsp_send_target_t target = {.fd = -1};
    pthread_mutex_lock(&b->mutex);
    /* Only the view's own client: a joined one gets the shared output, which
     * scoped_audio_payload holds back as well while the view is not admitted. */
    for (size_t i = 0; i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS && admitted(b, owner, generation); ++i) {
        const rtsp_client_slot_t *s = &b->rtsp_clients[i];
        if (!s->active || s->parked || !s->source_bound || s->video_id != owner) continue;
        if (s->played && s->scoped_audio && (target.fd = fcntl(s->fd, F_DUPFD_CLOEXEC, 0)) >= 0) {
            c300x_rtsp_writer_retain(s->writer);
            target.writer = s->writer;
            target.transport_tcp = true;
            target.channel = s->audio_interleaved_channel;
            target.slot = (int)i;
            target.video_id = s->video_id;
        }
        break;
    }
    pthread_mutex_unlock(&b->mutex);
    if (target.fd >= 0) {
        c300x_rtsp_send_targets(&target, 1, packet, len);
        c300x_video_bridge_rtp_packet(b->video);
    }
}

struct scoped_audio_target {
    media_bridge_t *bridge;
    unsigned long owner, generation;
};

static void send_scoped_audio(void *context, const unsigned char *packet, size_t len) {
    const struct scoped_audio_target *t = context;
    scoped_audio_packet(t->bridge, t->owner, t->generation, packet, len);
}

static bool still_admitted(media_bridge_t *b, unsigned long owner, unsigned long generation) {
    pthread_mutex_lock(&b->mutex);
    bool live = admitted(b, owner, generation);
    pthread_mutex_unlock(&b->mutex);
    return live;
}

/* False while the view is not admitted: its caller then sends no shared
 * output either, as the view's video goes to no joined client then. The
 * view can end while the packet is encoded: asked again after it. */
bool scoped_audio_payload(media_bridge_t *b, unsigned long owner, unsigned long generation,
                          const unsigned char *source_packet, const unsigned char *payload, size_t len, bool marker) {
    struct scoped_audio_target target = {b, owner, generation};
    return still_admitted(b, owner, generation)
        && c300x_audio_out_send(&b->scoped_audio_out, &b->mutex, source_packet, payload, len, marker,
                                send_scoped_audio, &target)
        && still_admitted(b, owner, generation);
}

void scoped_video_packet(media_bridge_t *b, unsigned long owner, unsigned long generation,
                         unsigned char *packet, int len, bool high) {
    size_t offset;
    if (!owner || len <= 12 || (!high && (packet[1] & 127) != 98) || !c300x_rtp_payload_offset(packet, len, &offset)
        || offset >= (size_t)len) return;
    /* [0]: the view's own client; then the station clients that joined it. */
    rtsp_send_target_t targets[1 + C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS] = {{.fd = -1}};
    size_t guests = 0;
    bool accepted = false;
    pthread_mutex_lock(&b->mutex);
    if (admitted(b, owner, generation)) {
        for (size_t i = 0; i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; ++i) {
            rtsp_client_slot_t *s = &b->rtsp_clients[i];
            if (!s->active || s->parked || !s->source_bound || s->video_id != owner) continue;
            if (snapshot_supported_path(b->scoped_snapshot_path))
                c300x_scoped_snapshot_feed(&b->scoped_snapshot, packet, (size_t)len, offset,
                                            packet[1] & 128 ? c300x_monotonic_ms() : 0);
            b->ondemand_video_seen = true;
            accepted = true;
            rtsp_send_target_t *target = &targets[0];
            /* A view started without a video track gets none (unit_media.h). */
            if (s->played && s->video_interleaved_channel >= 0 && (target->fd = fcntl(s->fd, F_DUPFD_CLOEXEC, 0)) >= 0) {
                c300x_rtsp_writer_retain(s->writer);
                target->writer = s->writer;
                target->transport_tcp = true;
                target->channel = s->video_interleaved_channel;
                target->slot = (int)i;
                target->video_id = s->video_id;
            }
            break;
        }
        /* Only they are played and not source-bound during a fixed view. */
        if (accepted)
            guests = c300x_rtsp_client_slots_send_targets(b->rtsp_clients, false, false, targets + 1,
                                                          C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS);
    }
    pthread_mutex_unlock(&b->mutex);
    bool own = targets[0].fd >= 0;
    if (accepted) {
        packet[1] = (packet[1] & 128) | 96;
        /* A joined client starts at a keyframe and has its own numbering; on
         * High the view's own client too. On Low that one takes the packets
         * as they come. The cache follows the view from its first packet, to
         * judge the stream's first keyframe for both. */
        size_t first = own ? 0 : 1;
        c300x_media_gop_forward(C300X_MEDIA_GOP_ONDEMAND, targets + first, guests + own, own && !high, packet,
                                (size_t)len);
        if (own || guests) c300x_video_bridge_rtp_packet(b->video);
    }
}

bool scoped_unit_high_locked(const media_bridge_t *b, unsigned long owner) {
    return owner && !strncmp(b->scoped_snapshot_path, "/outdoor-units/", 15)
        && c300x_local_high_live_enabled(b->config);
}

void scoped_high_packets(media_bridge_t *b, unsigned long owner, unsigned long generation,
                         struct c300x_local_high *high) {
    for (int i = 0, n; i < 32 && (n = c300x_local_high_read(high)) > 0; ++i)
        scoped_video_packet(b, owner, generation, high->packet, n, true);
}
