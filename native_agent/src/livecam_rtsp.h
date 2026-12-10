#ifndef C300X_LIVECAM_RTSP_H
#define C300X_LIVECAM_RTSP_H

#include "livecam_rtp.h"

#include <poll.h>

#define C300X_LIVECAM_URL_LEN 256

/* An RTSP client for one H.264 stream, carried on its own connection
 * (interleaved). Nothing in it blocks: the agent's loop polls its socket. */
struct c300x_livecam_rtsp {
    int fd;
    int state;
    int cseq;
    int channel;                /* the connection's channel that carries the video */
    long long deadline_ms;      /* of the step under way, or for the next packet */
    long long keepalive_ms;
    int keepalive_interval_ms;
    const char *error;          /* why it ended, "" while it runs */
    unsigned long dropped;      /* pictures of the ended stream that were not passed on */
    unsigned short port;
    char host[16];
    void *tls;
    char url[C300X_LIVECAM_URL_LEN + 40]; /* without the name and password */
    char auth[200];             /* the header line that carries them, or "" */
    char base[C300X_LIVECAM_URL_LEN + 40];
    char control[2 * C300X_LIVECAM_URL_LEN + 48];
    char session_control[2 * C300X_LIVECAM_URL_LEN + 48];
    char outgoing[2 * C300X_LIVECAM_URL_LEN + 560];
    size_t sent, outgoing_len;
    short write_events;
    long long write_deadline;
    char session[64];
    char sets[512];
    unsigned char *in;
    size_t in_used;
    struct c300x_livecam_rtp rtp;
    c300x_livecam_nal_fn sink;
    void *context;
};

/* RTSP or RTSPS with an IPv4 address: a name
 * would have the agent's loop wait for a name server. */
int c300x_livecam_url_valid(const char *url);
int c300x_livecam_describe(struct c300x_livecam_rtsp *rtsp, const char *sdp);
int c300x_livecam_control_peer(const struct c300x_livecam_rtsp *rtsp, const char *url);
int c300x_livecam_control_url(const struct c300x_livecam_rtsp *rtsp, char *control, size_t capacity);
void c300x_livecam_rtsp_init(struct c300x_livecam_rtsp *rtsp);
int c300x_livecam_rtsp_open(struct c300x_livecam_rtsp *rtsp, const char *url,
    c300x_livecam_nal_fn sink, void *context);
int c300x_livecam_rtsp_open_pair(struct c300x_livecam_rtsp *rtsp, const char *url,
    c300x_livecam_nal_fn sink, void *context, const char *identity, const char *key);
int c300x_livecam_rtsp_active(const struct c300x_livecam_rtsp *rtsp);
int c300x_livecam_rtsp_prepare(const struct c300x_livecam_rtsp *rtsp, struct pollfd *fd);
void c300x_livecam_rtsp_tick(struct c300x_livecam_rtsp *rtsp, const struct pollfd *fd);
void c300x_livecam_rtsp_close(struct c300x_livecam_rtsp *rtsp);

#endif
