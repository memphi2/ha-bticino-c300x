#ifndef C300X_LIVECAM_RTP_H
#define C300X_LIVECAM_RTP_H

#include <stddef.h>

/* The largest picture unit taken: a key frame of a camera at full size. */
#define C300X_LIVECAM_NAL_MAX (512 * 1024)

/* One H.264 unit without a start code. */
typedef void (*c300x_livecam_nal_fn)(void *context, const unsigned char *nal, size_t len);

/* RTP packets of one H.264 stream (RFC 6184, single units, STAP-A and FU-A)
 * to the units they carry, in order, and an access unit delimiter after the
 * packet that ends a picture (RTP marker). */
struct c300x_livecam_rtp {
    unsigned char *nal; /* a unit that arrives in pieces */
    size_t used;
    int open;           /* its first piece arrived and none was lost since */
    int payload_type;
    int sequence;       /* of the last packet, -1 before the first */
    unsigned long dropped;
    c300x_livecam_nal_fn sink;
    void *context;
};

int c300x_livecam_rtp_init(struct c300x_livecam_rtp *rtp, int payload_type,
    c300x_livecam_nal_fn sink, void *context);
void c300x_livecam_rtp_packet(struct c300x_livecam_rtp *rtp, const unsigned char *packet, size_t len);
/* The stream's parameter sets as its description names them: base64, comma separated. */
void c300x_livecam_rtp_parameter_sets(struct c300x_livecam_rtp *rtp, const char *sets);
void c300x_livecam_rtp_free(struct c300x_livecam_rtp *rtp);

#endif
