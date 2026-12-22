#include "c100x_activation.h"

#ifndef C100X_ACTIVATION_MIN_UPTIME_MS
#define C100X_ACTIVATION_MIN_UPTIME_MS 120000
#endif

/* The station's verdict (station_busy.h), the display job, the display's
 * own lease, and the station's uptime. */
const char *c100x_reboot_gate(const struct c100x_activation *activation,
    const struct c100x_activation_inputs *inputs)
{
    if (!inputs->reboot_allowed) return "reboot_disabled";
    if (inputs->station_busy != NULL) return inputs->station_busy;
    if (c100x_activation_busy(activation)) return "station_busy";
    if (inputs->lease && inputs->lease_blocked) return "display_busy";
    if (inputs->now_ms < C100X_ACTIVATION_MIN_UPTIME_MS) return "starting";
    return NULL;
}
