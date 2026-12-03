#include "time_util.h"

#include <errno.h>
#include <time.h>

long long c300x_monotonic_ms(void)
{
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now) != 0) {
        return 0;
    }
    return ((long long)now.tv_sec * 1000LL) + ((long long)now.tv_nsec / 1000000LL);
}

void c300x_sleep_ms(int delay_ms)
{
    struct timespec requested;
    struct timespec remaining;

    requested.tv_sec = delay_ms / 1000;
    requested.tv_nsec = (long)(delay_ms % 1000) * 1000000L;
    while (nanosleep(&requested, &remaining) != 0 && errno == EINTR) {
        requested = remaining;
    }
}

void c300x_utc_now(char *out, size_t out_len)
{
    time_t now = time(NULL);
    struct tm tm_value;

    if (out_len == 0) {
        return;
    }
    gmtime_r(&now, &tm_value);
    strftime(out, out_len, "%Y-%m-%dT%H:%M:%SZ", &tm_value);
}
