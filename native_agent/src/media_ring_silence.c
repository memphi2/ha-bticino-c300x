#include "media_ring_silence.h"

#include <fcntl.h>
#include <string.h>
#include <unistd.h>

#include "time_util.h"

#define SILENCE_PACKET_BYTES (12 + C300X_RING_SILENCE_FRAME_BYTES)

struct silence_target {
    int fd;
    struct c300x_rtsp_writer *writer;
    int channel;
    uint16_t seq;
    uint32_t ts, ssrc;
};

static uint32_t mix32(uint32_t value)
{
    value ^= value >> 16;
    value *= 0x7feb352du;
    value ^= value >> 15;
    value *= 0x846ca68bu;
    return value ^ (value >> 16);
}

void c300x_ring_silence_setup_locked(rtsp_client_slot_t *slot, int channel)
{
    uint32_t seed = mix32((uint32_t)slot->video_id ^ (uint32_t)c300x_monotonic_ms());
    slot->ring_silence = true;
    slot->audio_interleaved_channel = channel;
    slot->silence_ssrc = mix32(seed ^ 0x50434d55u) | 1u;
    slot->silence_seq = (uint16_t)seed;
    slot->silence_ts = mix32(seed + 1u);
}

static bool silence_client(const rtsp_client_slot_t *slot)
{
    return slot->active && slot->fd >= 0 && slot->ring_preview && slot->ring_silence && slot->played && !slot->parked
        && slot->transport_tcp && slot->writer != NULL && !c300x_rtsp_writer_retired(slot->writer);
}

void c300x_ring_silence_tick(media_bridge_t *bridge, struct c300x_ring_silence *silence, long long now_ms)
{
    struct silence_target targets[C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS];
    size_t count = 0;
    int frames = 0, skipped = 0;
    bool any = false;

    if (silence->pace.next_ms ? now_ms < silence->pace.next_ms : now_ms < silence->idle_until) return;
    pthread_mutex_lock(&bridge->mutex);
    for (size_t i = 0; i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; ++i) {
        if ((any = silence_client(&bridge->rtsp_clients[i]))) break;
    }
    if (any) frames = c300x_talk_pace_due(&silence->pace, now_ms, &skipped);
    for (size_t i = 0; frames > 0 && i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; ++i) {
        rtsp_client_slot_t *slot = &bridge->rtsp_clients[i];
        if (!silence_client(slot)) continue;
        int fd = fcntl(slot->fd, F_DUPFD_CLOEXEC, 0);
        if (fd < 0) continue;
        c300x_rtsp_writer_retain(slot->writer);
        /* Frames left out still move the clock on: the timestamps stay on it. */
        uint32_t ts = slot->silence_ts + (uint32_t)skipped * C300X_RING_SILENCE_FRAME_BYTES;
        targets[count++] = (struct silence_target){
            .fd = fd, .writer = slot->writer, .channel = slot->audio_interleaved_channel,
            .seq = slot->silence_seq, .ts = ts, .ssrc = slot->silence_ssrc,
        };
        slot->silence_seq = (uint16_t)(slot->silence_seq + frames);
        slot->silence_ts = ts + (uint32_t)frames * C300X_RING_SILENCE_FRAME_BYTES;
    }
    pthread_mutex_unlock(&bridge->mutex);
    if (!count) {
        silence->pace.next_ms = 0;
        silence->idle_until = now_ms + C300X_TALK_PACE_FRAME_MS;
        return;
    }

    unsigned char packet[SILENCE_PACKET_BYTES];
    memset(packet + 12, 0xff, C300X_RING_SILENCE_FRAME_BYTES); /* PCMU silence. */
    packet[0] = 0x80;
    packet[1] = C300X_RING_SILENCE_PAYLOAD_TYPE;
    for (size_t t = 0; t < count; ++t) {
        const struct silence_target *target = &targets[t];
        for (int k = 0; k < frames; ++k) {
            uint16_t seq = (uint16_t)(target->seq + k);
            uint32_t ts = target->ts + (uint32_t)k * C300X_RING_SILENCE_FRAME_BYTES;
            packet[2] = (unsigned char)(seq >> 8);
            packet[3] = (unsigned char)seq;
            packet[4] = (unsigned char)(ts >> 24);
            packet[5] = (unsigned char)(ts >> 16);
            packet[6] = (unsigned char)(ts >> 8);
            packet[7] = (unsigned char)ts;
            packet[8] = (unsigned char)(target->ssrc >> 24);
            packet[9] = (unsigned char)(target->ssrc >> 16);
            packet[10] = (unsigned char)(target->ssrc >> 8);
            packet[11] = (unsigned char)target->ssrc;
            if (c300x_rtsp_send_interleaved(target->writer, target->fd, target->channel, packet, sizeof(packet)) < 0)
                break;
        }
        close(target->fd);
        c300x_rtsp_writer_release(target->writer);
    }
}

struct timeval c300x_ring_silence_wait(const struct c300x_ring_silence *silence, long long now_ms)
{
    /* Without a client the loop keeps its own pace: a frame at most. */
    return c300x_talk_pace_wait(&silence->pace, now_ms);
}
