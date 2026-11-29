#ifndef C300X_MEDIA_SCOPED_H
#define C300X_MEDIA_SCOPED_H

#include "c300x_agent.h"
#include "media_unit.h"
#include "media_rtsp_io.h"
#include "media_bridge_state.h"

struct c300x_scoped_view {
    unsigned long owner, generation;
    char path[80], target[C300X_MEDIA_TARGET_LEN], unit_dial[C300X_MEDIA_DEVADDR_LEN];
    int setup, playing, channel, audio_channel; /* setup: 1 video, 2 audio track. */
};

/* The namespace is reserved even for invalid or nonexistent sources. */
const char *c300x_scoped_path(const char *uri);
int c300x_scoped_resolve(const struct c300x_config *config, const char *path, char *target, char *unit_dial);
#define C300X_SCOPED_SDES "a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:"
int c300x_scoped_invite_reply(const char *response, const char *call_id);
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
