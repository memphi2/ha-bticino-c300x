#ifndef C300X_TIME_UTIL_H
#define C300X_TIME_UTIL_H

#include <stddef.h>
#include <time.h>

long long c300x_monotonic_ms(void);

/* Sleeps the whole time, also when signals interrupt it. */
void c300x_sleep_ms(int delay_ms);

/* The wall clock as 2026-01-31T12:00:00Z; out keeps what fits. */
void c300x_utc_now(char *out, size_t out_len);

/* Whole seconds for timers that must not follow wall-clock steps (NTP sync
 * after boot, a manual date change); never 0, which timers read as unset. */
static inline time_t c300x_monotonic_seconds(void)
{
    return (time_t)(c300x_monotonic_ms() / 1000) + 1;
}

#endif
