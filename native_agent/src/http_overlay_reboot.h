#ifndef C300X_HTTP_OVERLAY_REBOOT_H
#define C300X_HTTP_OVERLAY_REBOOT_H

#include "http_service_commands.h"
#include "station_busy.h"

/* One loop step: when the patches of an earlier agent wait for a start of the
 * station, start it once, right after the agent's own start, while the
 * station is not busy (station_busy.h). Until then the overlay takes no
 * patch and the capabilities answer says takeover_pending. */
void c300x_overlay_reboot_step(const struct c300x_config *config, const struct c300x_station_activity *activity,
    c300x_schedule_command_fn schedule);

#endif
