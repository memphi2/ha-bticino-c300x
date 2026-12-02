#define _POSIX_C_SOURCE 200809L
#include "media_local_high.h"
#include "c300x_agent.h"
#include "device_detect.h"
#include "device_media.h"
#include "media_audio.h"
#include "pthread_compat.h"
#include "time_util.h"

#include <netinet/in.h>
#include <stdlib.h>
#include <sys/socket.h>
#include <unistd.h>

#define HIGH_PACKET_CAPACITY 2048

bool c300x_local_high_supported(const struct c300x_config *c) {
    return c->video_enabled && c300x_device_camera_has_dual_quality();
}

bool c300x_local_high_ring_enabled(const struct c300x_config *c) {
    return __atomic_load_n(&c->video_av_ring_high_resolution, __ATOMIC_RELAXED) && c300x_local_high_supported(c);
}

bool c300x_local_high_live_enabled(const struct c300x_config *c) {
    return __atomic_load_n(&c->video_av_high_resolution, __ATOMIC_RELAXED) && c300x_local_high_supported(c);
}

int c300x_local_high_camera_quality(const struct c300x_config *c) {
    return __atomic_load_n(&c->video_av_high_resolution, __ATOMIC_RELAXED) ? 0 : 1;
}

static void *attach_high(void *arg) {
    struct c300x_local_high *h = arg;
    atomic_store(&h->reply, c300x_device_media_local_high(h->port, true) ? 1 : -1);
    return NULL;
}

static void start_high(struct c300x_local_high *h) {
    struct sockaddr_in addr = {.sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_LOOPBACK)};
    socklen_t len = sizeof(addr);
    int buffer = 512 * 1024;
    h->attempted = true;
    h->packet = malloc(HIGH_PACKET_CAPACITY);
    if (!h->packet) goto fallback;
    h->fd = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
    if (h->fd < 0) goto fallback;
    (void)setsockopt(h->fd, SOL_SOCKET, SO_RCVBUF, &buffer, sizeof(buffer));
    if (bind(h->fd, (struct sockaddr *)&addr, len) != 0
        || getsockname(h->fd, (struct sockaddr *)&addr, &len) != 0) goto fallback;
    h->port = ntohs(addr.sin_port);
    h->deadline = c300x_monotonic_ms() + 2200;
    atomic_init(&h->reply, 0);
    if (pthread_create(&h->attach_worker, NULL, attach_high, h) != 0) goto fallback;
    h->worker_started = true;
    return;
fallback:
    h->fallback = true;
    if (h->fd >= 0) close(h->fd);
    h->fd = -1;
    free(h->packet);
    h->packet = NULL;
}

bool c300x_local_high_hold_low(struct c300x_local_high *h) {
    if (!h) return false;
    if (!h->attempted) start_high(h);
    return !h->fallback;
}

int c300x_local_high_read(struct c300x_local_high *h) {
    if (!h || h->fd < 0 || h->fallback) return 0;
    int reply = atomic_load(&h->reply);
    if (reply <= 0) goto no_packet;
    struct sockaddr_in from;
    socklen_t len = sizeof(from);
    unsigned char *packet = h->packet;
    ssize_t n = recvfrom(h->fd, packet, HIGH_PACKET_CAPACITY, MSG_DONTWAIT | MSG_TRUNC,
                         (struct sockaddr *)&from, &len);
    size_t offset;
    if (n > 12 && n <= HIGH_PACKET_CAPACITY && len == sizeof(from)
        && from.sin_family == AF_INET && from.sin_addr.s_addr == htonl(INADDR_LOOPBACK)
        && ((packet[1] & 127) == 96 || (packet[1] & 127) == 98)
        && c300x_rtp_payload_offset(packet, (size_t)n, &offset) && offset < (size_t)n) {
        h->streaming = true;
        return (int)n;
    }
no_packet:
    if (!h->streaming && (reply < 0 || c300x_monotonic_ms() >= h->deadline)) h->fallback = true;
    return 0;
}

void c300x_local_high_close(struct c300x_local_high *h) {
    if (h->worker_started) {
        pthread_join(h->attach_worker, NULL);
        /* A timeout is not proof the station did not add the recipient. */
        (void)c300x_device_media_local_high(h->port, false);
        h->worker_started = false;
    }
    if (h->fd >= 0) close(h->fd);
    h->fd = -1;
    free(h->packet);
    h->packet = NULL;
}
