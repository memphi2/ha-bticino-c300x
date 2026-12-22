#ifndef C300X_MEDIA_TALKBACK_H
#define C300X_MEDIA_TALKBACK_H

#include <netinet/in.h>
#include "media_bridge_state.h"
#include "media_srtp.h"

#define MEDIA_AUDIO_PACKET_MS 20
#define MEDIA_AUDIO_TIMESTAMP_STEP 160
#define MEDIA_AUDIO_PAYLOAD_TYPE 98
#define MEDIA_AUDIO_SILENCE_PAYLOAD 0x00
#define MEDIA_TALKBACK_SILENCE_GRACE_MS (MEDIA_AUDIO_PACKET_MS * 2)
#define RING_AUDIO_PAYLOAD_TYPE 96
#define RTSP_BACKCHANNEL_PCMA_PAYLOAD_TYPE 8
#define RTSP_BACKCHANNEL_PCMU_PAYLOAD_TYPE 0
#define RING_TALKBACK_SILENCE_GRACE_MS (MEDIA_AUDIO_PACKET_MS * 2)
#define HOME_CALL_TALKBACK_SILENCE_GRACE_MS (MEDIA_AUDIO_PACKET_MS * 2)

/* The bridge owns the proxy thread and its state. Callers hold bridge->mutex
 * for the locked helpers; the proxy and RTSP input acquire it themselves. */
bool ring_talkback_recent_locked(const media_bridge_t *bridge, long long now);
bool ondemand_talkback_recent_locked(const media_bridge_t *bridge, long long now);
bool home_call_talkback_recent_locked(const media_bridge_t *bridge, long long now);
void reset_backchannel_talkback_locked(media_bridge_t *bridge);
bool bridge_audio_codec_is_pcmu(const media_bridge_t *bridge);
unsigned char talkback_output_payload_type(
    const media_bridge_t *bridge,
    unsigned char speex_payload_type
);
void send_media_audio_silence_payload_type(
    int fd,
    int port,
    media_srtp_state_t *state,
    unsigned char payload_type
);
bool send_queued_talkback_payload_locked(
    media_bridge_t *bridge,
    int fd,
    int port,
    media_srtp_state_t *state,
    unsigned char payload_type,
    long long *last_talkback_ms
);
void skip_talk_slots_locked(
    media_bridge_t *bridge,
    media_srtp_state_t *state,
    int skipped,
    int slots,
    bool relayed
);
bool forward_rtsp_backchannel_packet(
    media_bridge_t *bridge,
    const unsigned char *packet,
    size_t packet_len
);
bool udp_talkback_peer_allowed_locked(media_bridge_t *bridge, const struct sockaddr_in *sender);
bool udp_talkback_peer_allowed(media_bridge_t *bridge, const struct sockaddr_in *sender);
void *talkback_proxy_thread(void *arg);

#endif
