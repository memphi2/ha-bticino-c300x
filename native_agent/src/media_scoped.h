#ifndef C300X_MEDIA_SCOPED_H
#define C300X_MEDIA_SCOPED_H

#include "c300x_agent.h"
#include "media_unit.h"
#include "media_rtsp_io.h"
#include "media_bridge_state.h"
#include "station_archive.h"

struct c300x_scoped_view {
    unsigned long owner, generation;
    char path[80], target[C300X_MEDIA_TARGET_LEN], unit_dial[C300X_MEDIA_DEVADDR_LEN];
    int setup, playing, channel, audio_channel, back_channel; /* setup: 1 video, 2 audio, 4 backchannel. */
    int audio_only; /* The unit has no camera (unit_media.h): no video track. */
    char unit[C300X_UNIT_WHERE_LEN]; /* A unit's id; empty for a camera. */
};

/* The namespace is reserved even for invalid or nonexistent sources. */
const char *c300x_scoped_path(const char *uri);
int c300x_scoped_resolve(const struct c300x_config *config, const char *path, char *target, char *unit_dial);
/* Listen only: the dialog's door audio and its video, no backchannel track. */
#define C300X_SCOPED_SDP \
    "v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=Outdoor video\r\nc=IN IP4 0.0.0.0\r\nt=0 0\r\n" \
    "m=audio 0 RTP/AVP 0\r\na=rtpmap:0 PCMU/8000\r\na=control:streamid=0\r\n" \
    "m=video 0 RTP/AVP 96\r\na=rtpmap:96 H264/90000\r\na=fmtp:96 packetization-mode=1\r\na=control:streamid=1\r\n"
/* The client that starts an outdoor unit's view also talks: the station path's backchannel track. */
#define C300X_SCOPED_TALK_SDP C300X_SCOPED_SDP \
    "m=audio 0 RTP/AVP 8 0\r\na=rtpmap:8 PCMA/8000\r\na=rtpmap:0 PCMU/8000\r\na=control:streamid=2\r\na=sendonly\r\n"
/* A listener of an audio-only dialog receives just its door audio. */
#define C300X_SCOPED_AUDIO_SDP \
    "v=0\r\no=- 0 0 IN IP4 127.0.0.1\r\ns=Outdoor audio\r\nc=IN IP4 0.0.0.0\r\nt=0 0\r\n" \
    "m=audio 0 RTP/AVP 0\r\na=rtpmap:0 PCMU/8000\r\na=control:streamid=0\r\n"
#define C300X_SCOPED_AUDIO_TALK_SDP C300X_SCOPED_AUDIO_SDP \
    "m=audio 0 RTP/AVP 8 0\r\na=rtpmap:8 PCMA/8000\r\na=rtpmap:0 PCMU/8000\r\na=control:streamid=2\r\na=sendonly\r\n"
/* An outdoor unit's path. The station drops the audio of a TVCC view and a camera has no speaker. */
int c300x_scoped_talk_path(const char *path);
#define C300X_SCOPED_SDES "a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:"
int c300x_scoped_invite_reply(const char *response, const char *call_id);
/* The station's answer to a view: 1 audio and video, 2 audio only (it
 * declined the video: m=video with port 0, or no m=video), 0 unusable. */
int c300x_scoped_answer(const char *response);
int c300x_scoped_ports(int *rtp, int *rtcp);
#define C300X_SCOPED_REASON_LEN 64
int c300x_scoped_request(struct c300x_scoped_view *view, media_bridge_t *bridge,
                         struct c300x_rtsp_writer *writer, int fd, const char *method,
                         const char *uri, const char *cseq, const char *transport,
                         int (*play)(struct c300x_scoped_view *, int, char *));
/* After a successful PLAY: deliver to this connection's slot on the channels
 * it set up. False when the slot or the session was revoked meanwhile. */
bool c300x_scoped_mark_played(const struct c300x_scoped_view *view, media_bridge_t *bridge,
                              int slot_index, int fd);
#endif
