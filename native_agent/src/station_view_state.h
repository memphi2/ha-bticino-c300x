#ifndef C300X_STATION_VIEW_STATE_H
#define C300X_STATION_VIEW_STATE_H

#include "c300x_agent.h"
#include "media_unit.h"
#include "outdoor_units.h"
#include "station_file_mark.h"
#include "station_view_store.h"

/* The station path's resolver state, shared by station_view_unit.c (what
 * the station's files say) and station_view_learn.c (what starts showed). */
struct c300x_station_view_state {
    int valid;
    struct c300x_station_file_mark files[2];
    char configured[C300X_MAX_ADDRESS_LEN];
    char standard[C300X_MEDIA_DEVADDR_LEN];
    char fallback[C300X_MEDIA_DEVADDR_LEN];
    char units[C300X_STATION_VIEW_UNITS_LEN]; /* archive.xml's unit addresses, "-" without one */
    char path[C300X_UNIT_PATH_LEN];
    int known; /* the default unit rang or was viewed: station-view-default-known */
    char known_path[C300X_UNIT_PATH_LEN];
};

/* The state, locked; refresh: brought up to the station's files as they
 * are now. Every call is followed by the unlock. */
struct c300x_station_view_state *c300x_station_view_lock(const struct c300x_config *config, int refresh);
void c300x_station_view_unlock(void);
/* Sets the fallback and writes it when it changed. */
void c300x_station_view_set_fallback(struct c300x_station_view_state *state, const char *fallback);

#endif
