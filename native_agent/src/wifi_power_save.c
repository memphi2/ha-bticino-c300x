#include "wifi_power_save.h"

#include "device_detect.h"
#include "time_util.h"

#include <limits.h>
#include <stdio.h>

static long long next_check_ms;
static int last_failed;

static void note(int ok, int changed)
{
    if (ok && changed) fprintf(stderr, "wifi: power save turned off\n");
    if (!ok && !last_failed) fprintf(stderr, "wifi: power save could not be turned off\n");
    last_failed = !ok;
}

int c300x_wifi_power_save_tick(const struct c300x_config *config, long long now_ms)
{
    if (config->wifi_power_save) return -1;
    if (now_ms >= next_check_ms) {
        struct c300x_wifi_link link;
        next_check_ms = now_ms + config->system_metrics_sample_interval_seconds * 1000LL;
        if (!c300x_device_identity_allows_writes()) return -1;
        if (c300x_wifi_read_power_save(&link) && link.power_save == 0) note(1, 0);
        else note(c300x_wifi_set_power_save(0, &link), 1);
    }
    long long remaining = next_check_ms - now_ms;
    return remaining > INT_MAX ? INT_MAX : (int)remaining;
}

int c300x_wifi_power_save_apply(const struct c300x_config *config, struct c300x_wifi_link *link)
{
    /* The next check follows a full interval after this write. */
    next_check_ms = c300x_monotonic_ms() + config->system_metrics_sample_interval_seconds * 1000LL;
    int ok = c300x_wifi_set_power_save(config->wifi_power_save, link);
    if (!config->wifi_power_save) note(ok, ok);
    return ok;
}
