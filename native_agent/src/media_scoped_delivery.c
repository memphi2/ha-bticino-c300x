#include "media_bridge_state.h"
#include "media_audio.h"

void scoped_video_packet(media_bridge_t *b, unsigned long owner, unsigned long generation,
                         unsigned char *packet, int len) {
    size_t offset;
    if (!owner || len <= 12 || (packet[1] & 127) != 98 || !c300x_rtp_payload_offset(packet, len, &offset)
        || offset >= (size_t)len) return;
    rtsp_send_target_t target = {.fd = -1};
    pthread_mutex_lock(&b->mutex);
    if (b->scoped_owner == owner && b->media_generation == generation && !b->relay_stop
        && !b->sip_stop && !b->ring_call_active && !b->home_call_started) {
        for (size_t i = 0; i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; ++i) {
            rtsp_client_slot_t *s = &b->rtsp_clients[i];
            if (!s->active || s->parked || !s->source_bound || s->video_id != owner) continue;
            b->ondemand_video_seen = true;
            if (s->played && (target.fd = fcntl(s->fd, F_DUPFD_CLOEXEC, 0)) >= 0) {
                c300x_rtsp_writer_retain(s->writer);
                target.writer = s->writer;
                target.transport_tcp = true;
                target.channel = s->video_interleaved_channel;
            }
            break;
        }
    }
    pthread_mutex_unlock(&b->mutex);
    if (target.fd >= 0) {
        packet[1] = (packet[1] & 128) | 96;
        c300x_rtsp_send_targets(&target, 1, packet, (size_t)len);
        c300x_video_bridge_rtp_packet(b->video);
    }
}
