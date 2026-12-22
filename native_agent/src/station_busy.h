#ifndef C300X_STATION_BUSY_H
#define C300X_STATION_BUSY_H

struct c300x_announce;
struct c300x_call_hub;
struct c300x_http_maintenance;
struct c300x_mic_capture;
struct c300x_video;

/* What runs on the station that an automatic restart must not cut off. */
struct c300x_station_activity {
    struct c300x_call_hub *calls;
    struct c300x_video *video;
    const struct c300x_announce *announce;
    const struct c300x_http_maintenance *maintenance;
    const struct c300x_mic_capture *mic;
    int door_events; /* the bus frames are heard: the station's calls can be seen */
};

/* The one verdict before an automatic restart of the station, the display or
 * the agent: NULL while the station is quiet, else why not.
 * call_state_unknown: the bus frames are not heard, or the station's call
 * state was not seen or answered yet since the agent started.
 * call_active, call_recent: the station's own calls (station_quiet.h), also
 * those that began before the agent started.
 * station_busy: a call, a ring or view, the agent's media, an announcement,
 * a microphone capture or a maintenance job of the agent runs. */
const char *c300x_station_busy_reason(const struct c300x_station_activity *activity);
/* 1 while c300x_station_busy_reason() names a reason. */
int c300x_station_busy(const struct c300x_station_activity *activity);

#endif
