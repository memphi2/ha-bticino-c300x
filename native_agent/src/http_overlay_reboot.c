#include "http_overlay_reboot.h"

#include "overlay_takeover.h"
#include "time_util.h"

#include <stdio.h>

#ifndef C300X_OVERLAY_REBOOT_WAIT_MS
#define C300X_OVERLAY_REBOOT_WAIT_MS 5000
#endif
#define CHECK_EVERY_MS 5000

void c300x_overlay_reboot_step(const struct c300x_config *config, const struct c300x_station_activity *activity,
    c300x_schedule_command_fn schedule)
{
    static long long started_ms, next_ms;
    static int settled;
    long long now = c300x_monotonic_ms();

    if (settled) {
        return;
    }
    started_ms = started_ms ? started_ms : now;
    if (now - started_ms < C300X_OVERLAY_REBOOT_WAIT_MS || now < next_ms) {
        return;
    }
    next_ms = now + CHECK_EVERY_MS;
    if (!c300x_overlay_takeover_pending()) {
        settled = 1;
        return;
    }
    if (!config->maintenance_enabled || !config->maintenance_reboot_enabled || c300x_station_busy(activity)) {
        return;
    }
    settled = 1;
    if (c300x_overlay_takeover_reboot_claim()) {
        fprintf(stderr, "overlay: the patches of an earlier agent wait for a start of the station\n");
        if (!schedule(C300X_REBOOT_PROGRAM, NULL, config->maintenance_reboot_delay_ms)) {
            fprintf(stderr, "overlay: the station could not be started again\n");
        }
    }
}
