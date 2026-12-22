#include "station_busy.h"

#include "announce.h"
#include "camera_update_guard.h"
#include "http_calls.h"
#include "http_maintenance.h"
#include "mic_capture.h"
#include "time_util.h"

const char *c300x_station_busy_reason(const struct c300x_station_activity *activity)
{
    const char *why = activity->door_events ? c300x_call_hub_quiet(activity->calls, c300x_monotonic_ms())
                                            : "call_state_unknown";

    if (why != NULL) {
        return why;
    }
    if (c300x_call_hub_busy(activity->calls) || c300x_camera_update_media_busy(activity->video)
        || c300x_announce_busy(activity->announce) || c300x_mic_capture_busy(activity->mic)
        || c300x_http_maintenance_busy(activity->maintenance)) {
        return "station_busy";
    }
    return NULL;
}

int c300x_station_busy(const struct c300x_station_activity *activity)
{
    return c300x_station_busy_reason(activity) != NULL;
}
