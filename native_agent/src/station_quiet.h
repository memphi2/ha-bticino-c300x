#ifndef C300X_STATION_QUIET_H
#define C300X_STATION_QUIET_H

/* What the bus says about the station's own calls, for the automatic
 * restarts (station_busy.h): its call state and the call frames, also those
 * of calls that began before the agent started. */

/* A call frame, or a change of the station's call state, holds an automatic
 * restart this long. */
#ifndef C300X_STATION_QUIET_MS
#define C300X_STATION_QUIET_MS 120000
#endif
/* A call that started on the bus without its end frame counts as running
 * for at most this long. */
#ifndef C300X_STATION_CALL_HOLD_MS
#define C300X_STATION_CALL_HOLD_MS 600000
#endif
/* While the call state is unknown, the station is asked again this often. */
#define C300X_STATION_ASK_RETRY_MS 30000

struct c300x_station_quiet {
    long long call_frame_ms; /* the last call frame */
    long long call_open_ms;  /* a call started and has not ended */
    long long change_ms;     /* the station's call state changed between two known states */
    long long ask_ms;        /* when the call state may be asked for next */
};

/* Every bus frame that is not the display's own. */
void c300x_station_quiet_frame(struct c300x_station_quiet *quiet, const char *frame, long long now);
/* The station's call state goes from before to code. */
void c300x_station_quiet_state(struct c300x_station_quiet *quiet, int before, int code, long long now);
/* NULL while nothing holds a restart; else call_state_unknown (no state seen
 * or asked yet), call_active (a call frame without its end, or any state
 * other than idle) or call_recent (within C300X_STATION_QUIET_MS of a call
 * frame or a change of the state). */
const char *c300x_station_quiet_reason(const struct c300x_station_quiet *quiet, int state, long long now);

#endif
