#ifndef C300X_HTTP_CALLS_H
#define C300X_HTTP_CALLS_H

#include <stddef.h>

#include "call_table.h"
#include "camera_catalog.h"
#include "door_contact.h"
#include "http_request.h"
#include "intercom_call.h"
#include "openwebnet_guard.h"
#include "openwebnet_post.h"
#include "outdoor_units.h"
#include "station_quiet.h"

struct c300x_config;
struct c300x_video;
struct c300x_video_control;

/* The station's outdoor units and calls, owned by the agent's loop. */
/* What an unlock resolved for the command it sent. Only the request that
 * owns the OpenWebNet worker runs again, so one is enough; it is stored
 * when that request's command starts, never by a request that waits. */
struct c300x_unlock_resolved {
    char unit[C300X_UNIT_WHERE_LEN];
    char lock_where[C300X_UNIT_WHERE_LEN];
    char call_id[33];
};

struct c300x_call_hub {
    struct c300x_calls calls;
    struct c300x_intercom intercom; /* the station's intercom call, never in calls */
    struct c300x_openwebnet_guard hangup_guard;
    struct c300x_openwebnet_guard dial_guard; /* idle query and dial share one worker owner */
    struct c300x_outdoor_units units;
    struct c300x_camera_catalog camera_catalog;
    int camera_view;
    struct c300x_call_sink sink;
    c300x_call_emit_fn emit;
    void *context;
    const struct c300x_config *config;
    struct c300x_video *const *video;
    const struct c300x_video_control *control;
    struct c300x_unlock_resolved unlock;
    int stopping; /* HA's hang-up or stop runs in its handler right now */
    char seen_path[C300X_UNIT_PATH_LEN]; /* empty: seen units are not kept */
    struct c300x_door_contacts doors;
    char doors_path[C300X_UNIT_PATH_LEN]; /* empty: door contacts are not kept */
    char media_path[C300X_UNIT_PATH_LEN]; /* empty: no unit's media is kept */
    char own_where[C300X_UNIT_WHERE_LEN]; /* the station's internal unit, empty while not read */
    char ring_media_call[C300X_CALL_ID_LEN]; /* current bus ring; no SIP dialog may be rebound to its successor */
    unsigned long retired_ring_session; /* zero is never a usable media generation */
    int ring_media_read;
    int seen_loaded;
    int station_asked; /* a calls request made sure the station was asked for its call state */
    struct c300x_openwebnet_post station_ask; /* the call state question, while it is out */
    struct c300x_station_quiet quiet; /* the station's calls as the automatic restarts see them */
    /* Reply metadata for the request that owns the command worker. */
    char intercom_peer[8];   /* empty for every unit (general, pager) */
    const char *intercom_kind;
    long long intercom_sent_ms;
};

void c300x_call_hub_init(struct c300x_call_hub *hub, const struct c300x_config *config,
                         c300x_call_emit_fn emit, void *context);
/* Where the hub reads the agent's media state from. */
void c300x_call_hub_bind(struct c300x_call_hub *hub, struct c300x_video *const *video,
                         const struct c300x_video_control *control);
/* Every bus frame, before it becomes an event. */
void c300x_call_hub_frame(struct c300x_call_hub *hub, const char *frame);
/* A frame of the aswm channel (to bt_answering_machine): only the display's
 * start of an intercom call is read from it. */
void c300x_call_hub_gui_frame(struct c300x_call_hub *hub, const char *frame);
/* Before an event goes out: 1 send it as it is, 2 send out instead. A ring
 * reaches it only once the duplicate filter let it through. */
int c300x_call_hub_event(struct c300x_call_hub *hub, const char *type, const char *data,
                         char *out, size_t out_len);
/* doorbell.media.closed as it goes out; data: its data as it came, which
 * names the media that closed (C300X_VIDEO_EVENT_RING, _VIEW, a bus end
 * frame); station_holds_media: its payload still reports the station's own
 * media (external_media_active). */
void c300x_call_hub_media_closed(struct c300x_call_hub *hub, const char *data, int station_holds_media);
int c300x_call_hub_timeout_ms(struct c300x_call_hub *hub);
/* The poll slot of the loop's call state question; fd -1 while none is out. */
void c300x_call_hub_prepare(const struct c300x_call_hub *hub, struct pollfd *fd);
void c300x_call_hub_tick(struct c300x_call_hub *hub);
/* At the agent's end: a question still out is dropped. */
void c300x_call_hub_close(struct c300x_call_hub *hub);
/* A ring, a view, an intercom call or the agent's media is live. */
int c300x_call_hub_busy(struct c300x_call_hub *hub);
/* What the station's own call state and the bus calls say against an
 * automatic restart now, or NULL (station_quiet.h). Until the call state is
 * known, the hub asks the station for it without waiting (c300x_call_hub_tick,
 * c300x_call_hub_prepare); the answer comes as a bus frame. */
const char *c300x_call_hub_quiet(struct c300x_call_hub *hub, long long now);
/* The outdoor units, read again from the station's files. */
const struct c300x_outdoor_units *c300x_call_hub_load_units(struct c300x_call_hub *hub);

struct c300x_openwebnet_async;

struct c300x_call_routes {
    struct c300x_call_hub *hub;
    struct c300x_video_control *control;
    struct c300x_video *video;
    struct c300x_openwebnet_async *openwebnet; /* NULL: OpenWebNet runs in place */
};

/* Zero when the request is not one of these routes. */
int c300x_http_calls_route(int client_fd, const struct c300x_call_routes *routes, const struct request *request);

#endif
