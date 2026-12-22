#include "station_quiet.h"

#include "station_state.h"

#include <stdlib.h>
#include <string.h>

void c300x_station_quiet_frame(struct c300x_station_quiet *quiet, const char *frame, long long now)
{
    int what;

    if (frame == NULL || strncmp(frame, "*8*", 3) != 0) {
        return;
    }
    what = atoi(frame + 3);
    /* Locks and lights are no call. */
    if (what >= 19 && what <= 22) {
        return;
    }
    quiet->call_frame_ms = now;
    if (what == 1 || what == 2) {
        quiet->call_open_ms = now;
    } else if (what == 3) {
        quiet->call_open_ms = 0;
    }
}

void c300x_station_quiet_state(struct c300x_station_quiet *quiet, int before, int code, long long now)
{
    if (before != C300X_STATION_STATE_UNKNOWN && before != code) {
        quiet->change_ms = now;
    }
}

const char *c300x_station_quiet_reason(const struct c300x_station_quiet *quiet, int state, long long now)
{
    if (state == C300X_STATION_STATE_UNKNOWN) return "call_state_unknown";
    if (state != 0 || (quiet->call_open_ms && now - quiet->call_open_ms < C300X_STATION_CALL_HOLD_MS)) {
        return "call_active";
    }
    if ((quiet->call_frame_ms && now - quiet->call_frame_ms < C300X_STATION_QUIET_MS)
        || (quiet->change_ms && now - quiet->change_ms < C300X_STATION_QUIET_MS)) {
        return "call_recent";
    }
    return NULL;
}
