#ifndef C300X_MEDIA_VIEW_JOIN_H
#define C300X_MEDIA_VIEW_JOIN_H

#include "media_bridge_state.h"

/* The station has one on-demand view at a time. A second connection that
 * needs the view it shows joins it; one that needs another source is
 * refused, and only an explicit start through the API ends the view. */

/* The view a new connection needs: a fixed unit or camera path's, else the
 * station path's. False for a path that has none. Reads the station's files:
 * call without the bridge lock. */
bool c300x_view_for_path(const struct c300x_config *config, const char *bound, const char *uri,
                         struct c300x_media_view *view);

#define C300X_VIEW_JOIN_SHARED 1 /* A fixed path joins the station path's view. */
#define C300X_VIEW_JOIN_FIXED 2  /* A station path, or another client of the same fixed path, joins a fixed view. */
#define C300X_VIEW_OTHER (-1)    /* A view of another source runs. */
int view_join_locked(const media_bridge_t *b, bool bound, const struct c300x_media_view *view);

/* Whether a view runs that a connection could join or be refused by as
 * another unit's; copies what it dials, *fixed: a fixed path owns it. */
int view_status_locked(const media_bridge_t *b, struct c300x_media_view *view, int *fixed);

/* Whether a start for target keeps the running session rather than taking
 * it over: the running view dials what target's view dials (as a connection
 * joins it), else, before anything is dialed, it is target's session. The
 * activation decides by it (c300x_media_session_keeps), and the status by
 * it below. */
int session_keeps_locked(const media_bridge_t *b, const char *target);
/* Whether a station-path start now joins the running fixed view and only
 * listens, rather than ending it. */
bool view_station_joins_locked(const media_bridge_t *b);

/* Marks the registered slot as joined; fixed: it asked for a fixed path. */
void view_joined_locked(media_bridge_t *b, int slot, int join, bool fixed);

/* Whether a fixed path may start its own view: no client is left. On an idle
 * station the clients an explicit stop parked belong to the ended view and
 * end here; evicted counts them. */
bool view_fixed_room_locked(media_bridge_t *b, int *evicted);

/* Whether a connection's DESCRIBE offers the door audio: a fixed path that
 * joins the station path's view takes the mode of its clients. */
bool view_wants_audio_locked(const media_bridge_t *b, int joined, const char *uri);

/* The X-C300X-Refusal reason of a refused connection. */
const char *view_refusal_locked(const media_bridge_t *b, int join);

/* The view's dialog dials view: what joins compare with until it stops.
 * Set when the view starts, before any connection can see it starting. */
void view_dialed_locked(media_bridge_t *b, const char *dial, int tvcc);

/* Unparked clients of a fixed path: in their own view, joined to the station
 * path's or to their unit's fixed view. */
int view_unit_clients_locked(const media_bridge_t *b);

/* The fixed view ends: the station clients that joined it end with it. */
void view_guests_end_locked(media_bridge_t *b);

/* The station path's view runs and nobody watches it. A viewer that joined
 * during a ring did not start the view, yet it can be the last to leave. */
bool view_unwatched_locked(const media_bridge_t *b);
/* At a ring's end only connections that play count: one still setting up
 * would otherwise keep the view nobody watches. */
bool view_unwatched_after_ring_locked(const media_bridge_t *b);
/* The same once no ring runs: while it rings, another connection may take
 * over, and the ring's end looks again. */
bool view_last_viewer_left_locked(const media_bridge_t *b);

/* running: a view started; else the dialog stopped, and a view whose start
 * went out ended. Either sends C300X_VIEW_CHANGED_EVENT, so Home Assistant
 * reads the view anew. Call without the bridge lock. */
void view_announce(media_bridge_t *b, bool running);

#endif
