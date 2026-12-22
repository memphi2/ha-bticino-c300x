#ifndef C100X_HTTP_DISPLAY_H
#define C100X_HTTP_DISPLAY_H

#include "c100x_activation.h"
#include "c100x_gui_presence.h"
#include "http_service_commands.h"
#include "station_busy.h"

/* Payload next to the agent's configuration; inert on a C300X. */
void c100x_display_init(struct c100x_activation *activation, const struct c300x_config *config);
/* One loop step with what the agent sees; schedules the reboot once it is
 * due. The station is judged as before every automatic restart
 * (station_busy.h). */
void c100x_display_step(struct c100x_activation *activation, const struct c300x_config *config,
    const struct c300x_station_activity *activity, const struct c100x_gui_presence *presence,
    c300x_schedule_command_fn schedule);

/* The capabilities' c100x_display member with its leading comma; "" on a C300X. */
void c100x_display_capability(const struct c100x_activation *activation, char *out, size_t out_len);
/* GET /api/v1/maintenance/c100x-display and its activate and restore actions,
 * after API authorization; 0 for other paths and on a C300X. */
int c100x_display_route(struct c100x_activation *activation, int fd, const struct c300x_config *config,
    const struct request *request);

#endif
