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
enum { C300X_SIP_HIGH_RING = 1, C300X_SIP_HIGH_OUTDOOR = 2 };
bool c300x_local_high_supported(const struct c300x_config *config);
bool c300x_local_high_enabled(const struct c300x_config *config, int mode);
bool c300x_local_high_hold_low(struct c300x_local_high *high);
int c300x_local_high_read(struct c300x_local_high *high);
void c300x_local_high_close(struct c300x_local_high *high);

#endif
