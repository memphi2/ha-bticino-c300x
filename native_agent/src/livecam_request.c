#include "livecam_request.h"
#include "livecam_tls.h"

#include <errno.h>
#include <stdio.h>
#include <sys/socket.h>

static ssize_t write_bytes(struct c300x_livecam_rtsp *r, const char *bytes, size_t size)
{
    return r->tls ? c300x_livecam_tls_write(r->tls, bytes, size)
        : send(r->fd, bytes, size, MSG_NOSIGNAL | MSG_DONTWAIT);
}

int c300x_livecam_flush(struct c300x_livecam_rtsp *r)
{
    ssize_t n = write_bytes(r, r->outgoing + r->sent, r->outgoing_len - r->sent);
    if (n > 0) {
        r->sent += (size_t)n;
        if (r->sent == r->outgoing_len) r->outgoing_len = r->sent = 0;
        r->write_events = POLLOUT;
    } else if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) {
        r->write_events = r->tls ? c300x_livecam_tls_events(r->tls) : POLLOUT;
    } else {
        return 0;
    }
    return 1;
}

void c300x_livecam_teardown(struct c300x_livecam_rtsp *r)
{
    if (!r->session[0] || r->outgoing_len) return;
    int n = snprintf(r->outgoing, sizeof(r->outgoing), "TEARDOWN %s RTSP/1.0\r\nCSeq: %d\r\nSession: %s\r\n%s\r\n",
        r->session_control, ++r->cseq, r->session, r->auth);
    if (n > 0 && (size_t)n < sizeof(r->outgoing)) (void)write_bytes(r, r->outgoing, (size_t)n);
}
