#ifndef C300X_MEDIA_LOCAL_HIGH_H
#define C300X_MEDIA_LOCAL_HIGH_H

#include <pthread.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>

struct c300x_config;

struct c300x_local_high {
    int fd, port;
    long long deadline;
    pthread_t attach_worker;
    atomic_int reply;
    unsigned char *packet;
    bool attempted, streaming, fallback, worker_started;
};

#define C300X_LOCAL_HIGH_INIT { .fd = -1 }
bool c300x_local_high_supported(const struct c300x_config *config);
/* A doorbell call's live picture reads the station's local High stream when
 * Doorbell calls is High, an outdoor unit's view when Live view is High. The
 * local stream is the station's active camera: a view adds it only after its
 * own dialog's video arrived, and a station-side switch ends the view. */
bool c300x_local_high_ring_enabled(const struct c300x_config *config);
bool c300x_local_high_live_enabled(const struct c300x_config *config);
/* The station-camera view's branch, 0 High or 1 Low, from Live view. Read
 * once at the view's start: a changed setting never mixes or strands branches. */
int c300x_local_high_camera_quality(const struct c300x_config *config);
bool c300x_local_high_hold_low(struct c300x_local_high *high);
int c300x_local_high_read(struct c300x_local_high *high);
void c300x_local_high_close(struct c300x_local_high *high);

#endif
