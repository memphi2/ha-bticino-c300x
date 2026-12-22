#define _POSIX_C_SOURCE 200809L

#include "media_talkback.h"
#include "media_audio.h"
#include "media_rtp_transport.h"
#include "talkback_g711.h"
#include "time_util.h"
#include "video_rtsp.h"

#include <errno.h>
#include <string.h>
#include <sys/select.h>
#include <unistd.h>

bool ring_talkback_recent_locked(const media_bridge_t *bridge, long long now) {
    return bridge->ring_last_talkback_ms > 0
        && now - bridge->ring_last_talkback_ms <= RING_TALKBACK_SILENCE_GRACE_MS;
}

bool ondemand_talkback_recent_locked(const media_bridge_t *bridge, long long now) {
    return bridge->ondemand_last_talkback_ms > 0
        && now - bridge->ondemand_last_talkback_ms <= MEDIA_TALKBACK_SILENCE_GRACE_MS;
}

bool home_call_talkback_recent_locked(const media_bridge_t *bridge, long long now) {
    return bridge->home_call_last_talkback_ms > 0
        && now - bridge->home_call_last_talkback_ms <= HOME_CALL_TALKBACK_SILENCE_GRACE_MS;
}

void reset_backchannel_talkback_locked(media_bridge_t *bridge) {
    if (bridge == NULL) {
        return;
    }
    bridge->talkback_queue_head = 0;
    bridge->talkback_queue_len = 0;
    bridge->talkback_pcm_count = 0;
    bridge->talkback_pcm_seq_initialized = false;
    bridge->talkback_pcm_next_seq = 0;
    bridge->talkback_backchannel_generation++;
    c300x_audio_out_reset(&bridge->rtsp_audio_out);
}

static bool queue_talkback_payload_locked(
    media_bridge_t *bridge,
    const unsigned char *payload,
    size_t payload_len,
    unsigned int generation
) {
    size_t index;

    if (
        bridge == NULL
        || payload == NULL
        || payload_len == 0
        || payload_len > RTSP_BACKCHANNEL_TALKBACK_PAYLOAD_MAX
        || bridge->talkback_backchannel_generation != generation
    ) {
        return false;
    }
    if (bridge->talkback_queue_len == RTSP_BACKCHANNEL_TALKBACK_QUEUE_FRAMES) {
        bridge->talkback_queue_head = (
            bridge->talkback_queue_head + 1
        ) % RTSP_BACKCHANNEL_TALKBACK_QUEUE_FRAMES;
        bridge->talkback_queue_len--;
    }
    index = (
        bridge->talkback_queue_head + bridge->talkback_queue_len
    ) % RTSP_BACKCHANNEL_TALKBACK_QUEUE_FRAMES;
    memcpy(bridge->talkback_queue[index].payload, payload, payload_len);
    bridge->talkback_queue[index].payload_len = payload_len;
    bridge->talkback_queue_len++;
    return true;
}

static bool pop_talkback_payload_locked(
    media_bridge_t *bridge,
    unsigned char *payload,
    size_t *payload_len
) {
    const talkback_queue_frame_t *frame;

    if (
        bridge == NULL
        || payload == NULL
        || payload_len == NULL
        || bridge->talkback_queue_len == 0
    ) {
        return false;
    }
    frame = &bridge->talkback_queue[bridge->talkback_queue_head];
    memcpy(payload, frame->payload, frame->payload_len);
    *payload_len = frame->payload_len;
    bridge->talkback_queue_head = (
        bridge->talkback_queue_head + 1
    ) % RTSP_BACKCHANNEL_TALKBACK_QUEUE_FRAMES;
    bridge->talkback_queue_len--;
    return true;
}

bool bridge_audio_codec_is_pcmu(const media_bridge_t *bridge) {
    return bridge != NULL && bridge->device_codec_pcmu != 0;
}

unsigned char talkback_output_payload_type(
    const media_bridge_t *bridge,
    unsigned char speex_payload_type
) {
    return bridge_audio_codec_is_pcmu(bridge)
        ? RTSP_BACKCHANNEL_PCMU_PAYLOAD_TYPE
        : speex_payload_type;
}

void send_media_audio_silence_payload_type(
    int fd,
    int port,
    media_srtp_state_t *state,
    unsigned char payload_type
) {
    unsigned char packet[12 + MEDIA_AUDIO_TIMESTAMP_STEP + 32];
    int payload_len = payload_type == RTSP_BACKCHANNEL_PCMU_PAYLOAD_TYPE
        ? MEDIA_AUDIO_TIMESTAMP_STEP
        : 1;

    if (state == NULL || !state->available) {
        return;
    }
    memset(packet, 0, sizeof(packet));
    packet[0] = 0x80;
    packet[1] = payload_type;
    store_be16(packet + 2, state->audio_seq);
    store_be32(packet + 4, state->audio_timestamp);
    store_be32(packet + 8, state->audio_ssrc);
    /* PCMU carries one byte per sample, including silence for the full 20 ms. */
    memset(packet + 12, payload_type == RTSP_BACKCHANNEL_PCMU_PAYLOAD_TYPE
        ? 0xFF : MEDIA_AUDIO_SILENCE_PAYLOAD, (size_t)payload_len);
    if (protect_and_send_srtp(state->audio, fd, port, packet, 12 + payload_len)) {
        state->audio_seq++;
        state->audio_timestamp += MEDIA_AUDIO_TIMESTAMP_STEP;
    }
}

bool send_queued_talkback_payload_locked(
    media_bridge_t *bridge,
    int fd,
    int port,
    media_srtp_state_t *state,
    unsigned char payload_type,
    long long *last_talkback_ms
) {
    unsigned char payload[RTSP_BACKCHANNEL_TALKBACK_PAYLOAD_MAX];
    unsigned char packet[512];
    size_t payload_len = 0;

    if (
        state == NULL
        || !state->available
        || last_talkback_ms == NULL
        || !pop_talkback_payload_locked(bridge, payload, &payload_len)
    ) {
        return false;
    }
    if (payload_len + 12 > sizeof(packet) - 32) {
        return true;
    }
    memset(packet, 0, sizeof(packet));
    packet[0] = 0x80;
    /* Never a marker: neither the station nor the vendor app sets one on talk audio. */
    packet[1] = payload_type;
    store_be16(packet + 2, state->audio_seq);
    store_be32(packet + 4, state->audio_timestamp);
    store_be32(packet + 8, state->audio_ssrc);
    memcpy(packet + 12, payload, payload_len);
    if (protect_and_send_srtp(state->audio, fd, port, packet, (int)(12 + payload_len))) {
        state->audio_seq++;
        state->audio_timestamp += MEDIA_AUDIO_TIMESTAMP_STEP;
        *last_talkback_ms = c300x_monotonic_ms();
    }
    return true;
}

/* Slots a late loop left out: the timestamp stays on the 20 ms grid and the
 * frames of that time go with them, the newest fill the slots sent now.
 * Not while the UDP talk relay sends: its packets filled those slots. */
void skip_talk_slots_locked(
    media_bridge_t *bridge,
    media_srtp_state_t *state,
    int skipped,
    int slots,
    bool relayed
) {
    if (skipped <= 0 || relayed || state == NULL || !state->available) {
        return;
    }
    state->audio_timestamp += (uint32_t)skipped * MEDIA_AUDIO_TIMESTAMP_STEP;
    while (bridge->talkback_queue_len > (size_t)slots) {
        bridge->talkback_queue_head = (
            bridge->talkback_queue_head + 1
        ) % RTSP_BACKCHANNEL_TALKBACK_QUEUE_FRAMES;
        bridge->talkback_queue_len--;
    }
}

static bool forward_ring_talkback_packet(
    media_bridge_t *bridge,
    const unsigned char *packet,
    ssize_t packet_len
) {
    media_srtp_state_t *state;
    unsigned char out[2048];
    size_t csrc_count;
    size_t header_len;
    size_t payload_len;
    bool ring_active;

    if (bridge == NULL || packet == NULL || packet_len <= 0) {
        return false;
    }

    pthread_mutex_lock(&bridge->mutex);
    ring_active = bridge->ring_call_active && !bridge->ring_call_stop;
    if (
        !ring_active
        || !bridge->ring_answered
        || !bridge->ring_audio_active
        || bridge->ring_srtp_state == NULL
    ) {
        pthread_mutex_unlock(&bridge->mutex);
        return ring_active;
    }
    if (packet_len < 12 || (packet[0] & 0xc0) != 0x80 || (packet[0] & 0x10) != 0) {
        pthread_mutex_unlock(&bridge->mutex);
        return true;
    }
    csrc_count = (size_t)(packet[0] & 0x0f);
    header_len = 12 + (csrc_count * 4);
    if ((size_t)packet_len <= header_len) {
        pthread_mutex_unlock(&bridge->mutex);
        return true;
    }
    payload_len = (size_t)packet_len - header_len;
    if (payload_len + 12 > sizeof(out) - 32) {
        pthread_mutex_unlock(&bridge->mutex);
        return true;
    }

    state = (media_srtp_state_t *)bridge->ring_srtp_state;
    memset(out, 0, sizeof(out));
    out[0] = 0x80;
    /* Relay the pre-encoded UDP talkback stream (ring-capture keepalive /
     * announcements). The bytes cannot be transcoded here, but a speex
     * stream must be restamped: the HA sender labels speex as 97 while the
     * ring SDP answer negotiates 96, and the device drops payload types
     * outside the negotiated map. A PCMU label (static 0) is never
     * restamped — in pcmu mode the negotiated type IS 0, and in speex mode
     * relabelling mu-law bytes as speex would decode as noise, so the
     * mismatched stream stays 0 and is dropped (silent) instead. */
    if (bridge_audio_codec_is_pcmu(bridge) || (packet[1] & 0x7f) == 0) {
        out[1] = packet[1] & 0x7f;
    } else {
        out[1] = RING_AUDIO_PAYLOAD_TYPE;
    }
    store_be16(out + 2, state->audio_seq);
    store_be32(out + 4, state->audio_timestamp);
    store_be32(out + 8, state->audio_ssrc);
    memcpy(out + 12, packet + header_len, payload_len);
    if (protect_and_send_srtp(
        state->audio,
        bridge->ring_audio_rtp_fd,
        bridge->ring_target_audio_port,
        out,
        (int)(12 + payload_len)
    )) {
        state->audio_seq++;
        state->audio_timestamp += MEDIA_AUDIO_TIMESTAMP_STEP;
        bridge->ring_last_talkback_ms = c300x_monotonic_ms();
    }
    pthread_mutex_unlock(&bridge->mutex);
    return true;
}

static bool forward_home_call_talkback_packet(
    media_bridge_t *bridge,
    const unsigned char *packet,
    ssize_t packet_len
) {
    media_srtp_state_t *state;
    unsigned char out[2048];
    size_t csrc_count;
    size_t header_len;
    size_t payload_len;
    bool home_call_active;

    if (bridge == NULL || packet == NULL || packet_len <= 0) {
        return false;
    }

    pthread_mutex_lock(&bridge->mutex);
    home_call_active = bridge->home_call_active && !bridge->home_call_stop;
    if (
        !home_call_active
        || !bridge->home_call_answered
        || bridge->home_call_srtp_state == NULL
    ) {
        pthread_mutex_unlock(&bridge->mutex);
        return home_call_active;
    }
    if (packet_len < 12 || (packet[0] & 0xc0) != 0x80 || (packet[0] & 0x10) != 0) {
        pthread_mutex_unlock(&bridge->mutex);
        return true;
    }
    csrc_count = (size_t)(packet[0] & 0x0f);
    header_len = 12 + (csrc_count * 4);
    if ((size_t)packet_len <= header_len) {
        pthread_mutex_unlock(&bridge->mutex);
        return true;
    }
    payload_len = (size_t)packet_len - header_len;
    if (payload_len + 12 > sizeof(out) - 32) {
        pthread_mutex_unlock(&bridge->mutex);
        return true;
    }

    state = (media_srtp_state_t *)bridge->home_call_srtp_state;
    memset(out, 0, sizeof(out));
    out[0] = 0x80;
    out[1] = talkback_output_payload_type(bridge, MEDIA_AUDIO_PAYLOAD_TYPE);
    store_be16(out + 2, state->audio_seq);
    store_be32(out + 4, state->audio_timestamp);
    store_be32(out + 8, state->audio_ssrc);
    memcpy(out + 12, packet + header_len, payload_len);
    if (protect_and_send_srtp(
        state->audio,
        bridge->home_call_audio_rtp_fd,
        bridge->home_call_target_audio_port,
        out,
        (int)(12 + payload_len)
    )) {
        state->audio_seq++;
        state->audio_timestamp += MEDIA_AUDIO_TIMESTAMP_STEP;
        bridge->home_call_last_talkback_ms = c300x_monotonic_ms();
    }
    pthread_mutex_unlock(&bridge->mutex);
    return true;
}

static bool forward_ondemand_talkback_packet(
    media_bridge_t *bridge,
    const unsigned char *packet,
    ssize_t packet_len
) {
    media_srtp_state_t *state;
    unsigned char out[2048];
    size_t csrc_count;
    size_t header_len;
    size_t payload_len;
    bool ondemand_active;

    if (bridge == NULL || packet == NULL || packet_len <= 0) {
        return false;
    }

    pthread_mutex_lock(&bridge->mutex);
    ondemand_active = (
        (bridge->media_active || bridge->ondemand_media_started)
        && !bridge->ondemand_media_stop
        && !bridge->stop_in_progress
    );
    if (!ondemand_active || bridge->ondemand_srtp_state == NULL) {
        pthread_mutex_unlock(&bridge->mutex);
        return ondemand_active;
    }
    if (packet_len < 12 || (packet[0] & 0xc0) != 0x80 || (packet[0] & 0x10) != 0) {
        pthread_mutex_unlock(&bridge->mutex);
        return true;
    }
    csrc_count = (size_t)(packet[0] & 0x0f);
    header_len = 12 + (csrc_count * 4);
    if ((size_t)packet_len <= header_len) {
        pthread_mutex_unlock(&bridge->mutex);
        return true;
    }
    payload_len = (size_t)packet_len - header_len;
    if (payload_len + 12 > sizeof(out) - 32) {
        pthread_mutex_unlock(&bridge->mutex);
        return true;
    }

    state = (media_srtp_state_t *)bridge->ondemand_srtp_state;
    memset(out, 0, sizeof(out));
    out[0] = 0x80;
    out[1] = talkback_output_payload_type(bridge, MEDIA_AUDIO_PAYLOAD_TYPE);
    store_be16(out + 2, state->audio_seq);
    store_be32(out + 4, state->audio_timestamp);
    store_be32(out + 8, state->audio_ssrc);
    memcpy(out + 12, packet + header_len, payload_len);
    if (protect_and_send_srtp(
        state->audio,
        bridge->ondemand_audio_rtp_fd,
        bridge->ondemand_target_audio_port,
        out,
        (int)(12 + payload_len)
    )) {
        state->audio_seq++;
        state->audio_timestamp += MEDIA_AUDIO_TIMESTAMP_STEP;
        bridge->ondemand_last_talkback_ms = c300x_monotonic_ms();
    }
    pthread_mutex_unlock(&bridge->mutex);
    return true;
}

static bool queue_speex_backchannel_packet(
    media_bridge_t *bridge,
    const unsigned char *packet,
    size_t packet_len,
    size_t header_len
) {
    size_t payload_len;
    unsigned int generation;

    if (bridge == NULL || packet == NULL || packet_len <= header_len) {
        return true;
    }
    payload_len = packet_len - header_len;
    pthread_mutex_lock(&bridge->mutex);
    generation = bridge->talkback_backchannel_generation;
    (void)queue_talkback_payload_locked(
        bridge,
        packet + header_len,
        payload_len,
        generation
    );
    pthread_mutex_unlock(&bridge->mutex);
    return true;
}

static bool forward_pcm_backchannel_packet(
    media_bridge_t *bridge,
    const unsigned char *packet,
    size_t packet_len,
    size_t header_len,
    unsigned char payload_type
) {
    const unsigned char *payload;
    size_t payload_len;
    size_t offset = 0;
    uint16_t sequence;
    unsigned int generation;
    bool pcma = payload_type == RTSP_BACKCHANNEL_PCMA_PAYLOAD_TYPE;
    bool pcmu = bridge_audio_codec_is_pcmu(bridge);

    if (bridge == NULL || packet == NULL || packet_len <= header_len) {
        return true;
    }
    payload = packet + header_len;
    payload_len = packet_len - header_len;
    sequence = load_be16(packet + 2);

    pthread_mutex_lock(&bridge->mutex);
    generation = bridge->talkback_backchannel_generation;
    if (
        !bridge->talkback_pcm_seq_initialized
        || bridge->talkback_pcm_next_seq != sequence
    ) {
        bridge->talkback_pcm_count = 0;
    }
    bridge->talkback_pcm_seq_initialized = true;
    bridge->talkback_pcm_next_seq = (uint16_t)(sequence + 1);
    pthread_mutex_unlock(&bridge->mutex);

    while (offset < payload_len) {
        int16_t samples[RTSP_BACKCHANNEL_FRAME_SAMPLES];
        unsigned char speex_payload[256];
        size_t speex_len = 0;
        size_t take;
        bool have_frame = false;

        pthread_mutex_lock(&bridge->mutex);
        if (bridge->talkback_backchannel_generation != generation) {
            pthread_mutex_unlock(&bridge->mutex);
            break;
        }
        take = RTSP_BACKCHANNEL_FRAME_SAMPLES - bridge->talkback_pcm_count;
        if (take > payload_len - offset) {
            take = payload_len - offset;
        }
        c300x_talkback_g711_store(
            bridge->talkback_pcm_buffer + bridge->talkback_pcm_count,
            payload + offset, take, pcma, pcmu && !pcma
        );
        bridge->talkback_pcm_count += take;
        offset += take;
        if (bridge->talkback_pcm_count == RTSP_BACKCHANNEL_FRAME_SAMPLES) {
            memcpy(samples, bridge->talkback_pcm_buffer, sizeof(samples));
            bridge->talkback_pcm_count = 0;
            have_frame = true;
        }
        pthread_mutex_unlock(&bridge->mutex);

        if (!have_frame) {
            continue;
        }
        if (pcmu) {
            c300x_talkback_g711_pcmu(
                speex_payload, samples, RTSP_BACKCHANNEL_FRAME_SAMPLES, !pcma
            );
            speex_len = RTSP_BACKCHANNEL_FRAME_SAMPLES;
        } else if (!speex_encode_pcm_frame(
            samples,
            speex_payload,
            sizeof(speex_payload),
            &speex_len
        )) {
            continue;
        }
        pthread_mutex_lock(&bridge->mutex);
        (void)queue_talkback_payload_locked(
            bridge,
            speex_payload,
            speex_len,
            generation
        );
        pthread_mutex_unlock(&bridge->mutex);
    }
    return true;
}

bool forward_rtsp_backchannel_packet(
    media_bridge_t *bridge,
    const unsigned char *packet,
    size_t packet_len
) {
    size_t header_len;
    unsigned char payload_type;

    if (bridge == NULL || packet == NULL || packet_len < 12) {
        return false;
    }
    if (!c300x_rtp_payload_offset(packet, (int)packet_len, &header_len)) {
        return true;
    }
    if (packet_len <= header_len) {
        return true;
    }
    payload_type = packet[1] & 0x7f;
    if (
        payload_type == C300X_TALKBACK_RTP_PAYLOAD_TYPE
        || payload_type == RING_AUDIO_PAYLOAD_TYPE
        || payload_type == MEDIA_AUDIO_PAYLOAD_TYPE
    ) {
        return queue_speex_backchannel_packet(bridge, packet, packet_len, header_len);
    }
    if (
        payload_type == RTSP_BACKCHANNEL_PCMA_PAYLOAD_TYPE
        || payload_type == RTSP_BACKCHANNEL_PCMU_PAYLOAD_TYPE
    ) {
        return forward_pcm_backchannel_packet(
            bridge,
            packet,
            packet_len,
            header_len,
            payload_type
        );
    }
    return true;
}

/* UDP carries no credential. Borrow admission only from a live, played RTSP
 * connection on the same host; optional RTSP credentials retain their policy.
 * This is peer binding, not protection against source-IP spoofing on the LAN. */
bool udp_talkback_peer_allowed_locked(media_bridge_t *bridge, const struct sockaddr_in *sender) {
    bool allowed = false;
    if (!bridge->talkback_stop && !bridge->stop_in_progress) {
        for (size_t i = 0; i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; i++) {
            const rtsp_client_slot_t *slot = &bridge->rtsp_clients[i];
            struct sockaddr_storage peer;
            socklen_t size = sizeof(peer);
            unsigned char pending;
            if (!slot->active || slot->source_bound || slot->unit_view || slot->view_guest || !slot->played
                || slot->parked || slot->fd < 0 || getpeername(slot->fd, (struct sockaddr *)&peer, &size) != 0) {
                continue;
            }
            /* A disconnected/shutdown socket can retain its peer address
             * until its RTSP worker unregisters the slot. Never consume data. */
            ssize_t live = recv(slot->fd, &pending, 1, MSG_PEEK | MSG_DONTWAIT);
            if (live == 0 || (live < 0 && errno != EAGAIN && errno != EWOULDBLOCK)) {
                continue;
            }
            if (peer.ss_family == AF_INET) {
                allowed = ((const struct sockaddr_in *)&peer)->sin_addr.s_addr == sender->sin_addr.s_addr;
            } else if (peer.ss_family == AF_INET6) {
                const struct in6_addr *address = &((const struct sockaddr_in6 *)&peer)->sin6_addr;
                allowed = IN6_IS_ADDR_V4MAPPED(address)
                    && memcmp(&address->s6_addr[12], &sender->sin_addr, sizeof(sender->sin_addr)) == 0;
            }
            if (allowed) break;
        }
    }
    return allowed;
}

bool udp_talkback_peer_allowed(media_bridge_t *bridge, const struct sockaddr_in *sender) {
    pthread_mutex_lock(&bridge->mutex);
    bool allowed = udp_talkback_peer_allowed_locked(bridge, sender);
    pthread_mutex_unlock(&bridge->mutex);
    return allowed;
}

void *talkback_proxy_thread(void *arg) {
    media_bridge_t *bridge = arg;
    unsigned char packet[2048];
    int listen_fd = bind_udp_port(C300X_TALKBACK_RTP_PORT);
    if (listen_fd < 0) {
        pthread_mutex_lock(&bridge->mutex);
        bridge->talkback_started = false;
        bridge->talkback_fd = -1;
        pthread_mutex_unlock(&bridge->mutex);
        return NULL;
    }

    pthread_mutex_lock(&bridge->mutex);
    bridge->talkback_fd = listen_fd;
    pthread_mutex_unlock(&bridge->mutex);

    while (true) {
        pthread_mutex_lock(&bridge->mutex);
        bool stop = bridge->talkback_stop;
        pthread_mutex_unlock(&bridge->mutex);
        if (stop) {
            break;
        }

        fd_set readfds;
        FD_ZERO(&readfds);
        FD_SET(listen_fd, &readfds);
        struct timeval timeout = {0, 200000};
        int ready = select(listen_fd + 1, &readfds, NULL, NULL, &timeout);
        if (ready <= 0) {
            continue;
        }

        struct sockaddr_in sender;
        socklen_t sender_len = sizeof(sender);
        ssize_t n = recvfrom(listen_fd, packet, sizeof(packet), 0,
            (struct sockaddr *)&sender, &sender_len);
        if (n > 0 && sender_len == sizeof(sender) && sender.sin_family == AF_INET
            && udp_talkback_peer_allowed(bridge, &sender)
            && !forward_ring_talkback_packet(bridge, packet, n)
            && !forward_home_call_talkback_packet(bridge, packet, n)) {
            /* No active protected session means discard, never raw localhost
             * forwarding into another application's audio pipeline. */
            (void)forward_ondemand_talkback_packet(bridge, packet, n);
        }
    }

    close(listen_fd);
    pthread_mutex_lock(&bridge->mutex);
    bridge->talkback_fd = -1;
    bridge->talkback_started = false;
    pthread_mutex_unlock(&bridge->mutex);
    return NULL;
}
