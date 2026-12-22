#ifndef C300X_MEDIA_RING_SIGNALING_H
#define C300X_MEDIA_RING_SIGNALING_H

#include "media_bridge_state.h"

#define SIP_BUFFER_SIZE 8192
#define RING_AUDIO_RTP_PORT 17030
#define RING_AUDIO_RTCP_PORT 17031
#define RING_VIDEO_RTP_PORT 16718
#define RING_VIDEO_RTCP_PORT 16719

/* The receiver owns the connected SIP socket, dialog and registration CSeq. */
bool build_ring_sdp(
    char *out,
    size_t out_len,
    const char *from_user,
    const char *audio_key,
    const char *video_key,
    bool audio_active,
    bool use_pcmu
);
bool send_ring_response(
    media_bridge_t *bridge,
    int fd,
    const char *invite,
    int code,
    const char *reason,
    const char *to_tag,
    const char *from_aor,
    const char *sdp
);
bool send_ring_register(
    media_bridge_t *bridge,
    int fd,
    const char *domain,
    const char *from_aor,
    int cseq
);
void send_ring_unregister(
    media_bridge_t *bridge,
    int fd,
    const char *domain,
    const char *from_aor,
    int cseq
);

#endif
