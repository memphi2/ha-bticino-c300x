#include "hum_tap.h"

#include "pthread_compat.h"
#include <stdlib.h>

static pthread_mutex_t tap_lock = PTHREAD_MUTEX_INITIALIZER;
static int listening;

static struct {
    int16_t *ring;
    size_t head;
    size_t count;
} tap;

int c300x_hum_tap_open(void)
{
    int16_t *ring = malloc(C300X_HUM_TAP_SAMPLES * sizeof(*ring));

    if (ring == NULL) {
        return 0;
    }
    pthread_mutex_lock(&tap_lock);
    tap.ring = ring;
    tap.head = 0;
    tap.count = 0;
    pthread_mutex_unlock(&tap_lock);
    __atomic_store_n(&listening, 1, __ATOMIC_RELAXED);
    return 1;
}

void c300x_hum_tap_close(void)
{
    int16_t *ring;

    __atomic_store_n(&listening, 0, __ATOMIC_RELAXED);
    pthread_mutex_lock(&tap_lock);
    ring = tap.ring;
    tap.ring = NULL;
    tap.count = 0;
    pthread_mutex_unlock(&tap_lock);
    free(ring);
}

int c300x_hum_tap_listening(void)
{
    return __atomic_load_n(&listening, __ATOMIC_RELAXED);
}

void c300x_hum_tap_put(const int16_t *samples, size_t count)
{
    if (!c300x_hum_tap_listening()) {
        return;
    }
    pthread_mutex_lock(&tap_lock);
    for (size_t index = 0; tap.ring != NULL && index < count && tap.count < C300X_HUM_TAP_SAMPLES; index++) {
        tap.ring[(tap.head + tap.count++) % C300X_HUM_TAP_SAMPLES] = samples[index];
    }
    pthread_mutex_unlock(&tap_lock);
}

size_t c300x_hum_tap_take(int16_t *out, size_t max)
{
    size_t taken = 0;

    pthread_mutex_lock(&tap_lock);
    while (tap.ring != NULL && taken < max && tap.count > 0) {
        out[taken++] = tap.ring[tap.head];
        tap.head = (tap.head + 1) % C300X_HUM_TAP_SAMPLES;
        tap.count--;
    }
    pthread_mutex_unlock(&tap_lock);
    return taken;
}
