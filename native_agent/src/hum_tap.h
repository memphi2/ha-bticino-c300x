#ifndef C300X_HUM_TAP_H
#define C300X_HUM_TAP_H

#include <stddef.h>
#include <stdint.h>

/* The door sound for a running hum learning: the packet path puts its
 * samples (after the codec, before the notches and the gain) into a ring of
 * about a second, the learning's worker takes them out. The ring exists only
 * while the tap is open; the packet path only copies. */
#define C300X_HUM_TAP_SAMPLES 8192

/* 0 without memory. */
int c300x_hum_tap_open(void);
void c300x_hum_tap_close(void);
int c300x_hum_tap_listening(void);
/* A full ring drops the rest: the worker is behind, not the call. */
void c300x_hum_tap_put(const int16_t *samples, size_t count);
size_t c300x_hum_tap_take(int16_t *out, size_t max);

#endif
