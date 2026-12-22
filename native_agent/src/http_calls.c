#include "http_calls.h"
#include "call_keepalive.h"
#include "http_scoped_snapshot.h"
#include "media_dial.h"
#include "media_bridge.h"
#include "http_cameras.h"
#include "http_intercom.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "c300x_agent.h"
#include "http_media_actions.h"
#include "station_view_unit.h"
#include "unit_media.h"
#include "http_util.h"
#include "json_util.h"
#include "openwebnet_async.h"
#include "openwebnet_call.h"
#include "string_util.h"
#include "time_util.h"
#include "video_control.h"
#include "video_rtsp.h"

#define CALLS_PREFIX "/api/v1/calls/"
/* Well-formed call ids in requests: 1-32 characters (the agent's own are shorter). */
#define REQUEST_CALL_ID_LEN ((int)sizeof(((struct c300x_unlock_resolved *)0)->call_id))
#define UNITS_PREFIX "/api/v1/outdoor-units/"

static void revoke_dial(struct c300x_call_hub *hub)
{
    if (hub->dial_guard.generation) c300x_openwebnet_guard_set(&hub->dial_guard, 0, 0);
}

/* The RTSP threads do not read the event loop's mutable call table. */
static void scoped_call_state(struct c300x_call_hub *hub)
{
    struct c300x_video *video = hub && hub->video ? *hub->video : NULL;
    if (hub && hub->dial_guard.generation && (hub->camera_view || c300x_calls_current(&hub->calls)))
        revoke_dial(hub);
    if (hub && hub->hangup_guard.generation && c300x_calls_current(&hub->calls))
        c300x_openwebnet_guard_set(&hub->hangup_guard, 0, 0);
    if (!video) return;
    const struct c300x_call *call = c300x_calls_current(&hub->calls);
    int confirmed = call && call->state == C300X_CALL_RINGING && call->press_seq == 1
        && c300x_calls_confirmed_ring(&hub->calls, call->id, call->unit);
    bool ring = call && !call->view;
    const char *ring_id = ring ? call->id : "";
    c300x_media_scoped_call_state(call != NULL, ring ? ring_id : NULL, ring ? call->press_seq : 0,
                                 confirmed ? call->id : NULL, confirmed ? call->unit : NULL);
    if (strcmp(hub->ring_media_call, ring_id) != 0) {
        if (hub->ring_media_call[0]) {
            /* Sample after publishing the transition: even a SIP leg that
             * started just before the old call retired cannot be reused. */
            struct c300x_video_status status = {0};
            c300x_media_bridge_status(video, &status);
            if (status.ring_call_active && status.picture_session)
                hub->retired_ring_session = status.picture_session;
        }
        c300x_copy_string(hub->ring_media_call, sizeof(hub->ring_media_call), ring_id);
        hub->ring_media_read = 0;
    }
}

static void save_seen(struct c300x_call_hub *hub)
{
    if (hub->seen_path[0]) (void)c300x_outdoor_units_save_seen(&hub->units, hub->seen_path);
}

/* Contact and camera metadata have their own stores, not new addresses. */
static void notify_units(struct c300x_call_hub *hub)
{
    char data[32];
    if (!hub->emit) return;
    snprintf(data, sizeof(data), "{\"count\":%d}", hub->units.count);
    hub->emit(hub->context, "outdoor_units.changed", data);
}

static void hub_emit(void *context, const char *type, const char *data)
{
    struct c300x_call_hub *hub = context;

    if (!strcmp(type, "intercom.call")) {
        if (hub->intercom.phase == C300X_INTERCOM_ENDED) c300x_openwebnet_guard_set(&hub->hangup_guard, 0, 0);
        else revoke_dial(hub);
    }
    if (!strcmp(type, "outdoor_units.changed")) save_seen(hub);
    if (hub->emit != NULL) {
        hub->emit(hub->context, type, data);
    }
}

void c300x_call_hub_init(struct c300x_call_hub *hub, const struct c300x_config *config,
                         c300x_call_emit_fn emit, void *context)
{
    memset(hub, 0, sizeof(*hub));
    c300x_openwebnet_post_init(&hub->station_ask);
    c300x_calls_init(&hub->calls, NULL);
    c300x_intercom_init(&hub->intercom, hub->calls.boot_id, hub_emit, hub);
    hub->config = config;
    hub->emit = emit;
    hub->context = context;
    hub->sink = (struct c300x_call_sink){hub_emit, hub, &hub->units, c300x_camera_view_frame};
    c300x_unit_state_path(config, "outdoor-units-seen", hub->seen_path, sizeof(hub->seen_path));
    c300x_unit_state_path(config, "outdoor-units-doors", hub->doors_path, sizeof(hub->doors_path));
    c300x_unit_state_path(config, C300X_UNIT_MEDIA_FILE, hub->media_path, sizeof(hub->media_path));
}

void c300x_call_hub_bind(struct c300x_call_hub *hub, struct c300x_video *const *video,
                         const struct c300x_video_control *control)
{
    hub->video = video;
    hub->control = control;
}

static void load_units(struct c300x_call_hub *hub)
{
    hub->sink.units = &hub->units;
    if (hub->config != NULL) {
        c300x_outdoor_units_load(&hub->units, C300X_ARCHIVE_XML_PATH, C300X_CONF_XML_PATH,
                                 hub->config->video_sip_devaddr);
    } else if (!hub->units.loaded) {
        static const struct c300x_station_archive nothing;
        c300x_outdoor_units_build(&hub->units, &nothing, "missing", "20");
    }
    if (!hub->seen_loaded) {
        hub->seen_loaded = 1;
        c300x_outdoor_units_load_seen(&hub->units, hub->seen_path);
        c300x_door_contacts_load(&hub->doors, hub->doors_path);
    }
    c300x_unit_media_apply(&hub->units, hub->media_path);
    c300x_calls_recheck_media(&hub->calls, &hub->sink);
}

const struct c300x_outdoor_units *c300x_call_hub_load_units(struct c300x_call_hub *hub)
{
    load_units(hub);
    return &hub->units;
}

/* The agent's media state, as its ring session and display guard see it. */
static void media_state(const struct c300x_call_hub *hub, struct c300x_call_media *media)
{
    struct c300x_video_status status;

    memset(media, 0, sizeof(*media));
    if (hub->video != NULL && *hub->video != NULL) {
        c300x_video_status(*hub->video, &status);
        media->ring_leg = status.ring_call_active;
        media->ha_answered = status.ring_answered || status.ring_answer_requested;
        media->external = status.external_media_active;
        media->agent = status.call_active || status.bridge_media_active || status.media_starting;
    }
    media->ha_hangup = hub->stopping;
    if (hub->control != NULL && hub->control->worker.owner_fd != C300X_REQUEST_WORKER_FREE) {
        /* On the media worker: until its request is answered or gone. */
        media->ha_hangup |= hub->control->job.op == C300X_VIDEO_CONTROL_HANGUP
            || hub->control->job.op == C300X_VIDEO_CONTROL_STOP;
    }
}

/* *8*65/66*<where>##: the door of that unit closed or opened. */
static void door_frame(struct c300x_call_hub *hub, const char *frame, const char *where, int open)
{
    int changed = 0;
    int omitted = hub->units.omitted_count;
    int index = c300x_outdoor_units_note_caller(&hub->units, where, &changed);
    if (changed || omitted != hub->units.omitted_count) c300x_calls_recheck_media(&hub->calls, &hub->sink);
    const struct c300x_outdoor_unit *unit = index >= 0 ? &hub->units.items[index] : NULL;
    int result = unit != NULL ? c300x_door_contacts_note(&hub->doors, unit->id, open, c300x_monotonic_ms()) : -1;
    char data[160];

    if (result == 2) {
        (void)c300x_door_contacts_save(&hub->doors, hub->doors_path);
    }
    if (changed) save_seen(hub);
    if (changed || result == 2) {
        notify_units(hub);
    }
    if (result > 0) {
        /* frame and where are bus digits, '#' and '*' only. */
        snprintf(data, sizeof(data), "{\"unit\":\"%s\",\"where\":\"%s\",\"raw\":\"%s\"}", unit->id, where, frame);
        hub_emit(hub, open ? "door.opened" : "door.closed", data);
    }
}

/* A frame that tells whether its unit has a camera (unit_media.h). A view
 * frame counts only with this station's own internal unit, read once. */
static void media_frame(struct c300x_call_hub *hub, const char *frame, struct c300x_outdoor_unit *unit)
{
    char where[C300X_UNIT_WHERE_LEN];
    int video;
    if (unit == NULL) return;
    if (!c300x_unit_media_frame(frame, hub->own_where, &video, where, sizeof(where))) return;
    int index = c300x_outdoor_units_unique_caller(&hub->units, where);
    if (index >= 0 && unit == &hub->units.items[index] && c300x_unit_media_learn(hub->media_path, unit->id, video)) {
        unit->video = video;
        notify_units(hub);
    }
}

/* An INVITE names no entrance. Only the first press's unambiguous caller
 * can learn from its leg; the default and a later press cannot inherit it. */
static void ring_media(struct c300x_call_hub *hub)
{
    if (!hub->ring_media_call[0] || hub->ring_media_read) return;
    const struct c300x_call *call = c300x_calls_current(&hub->calls);
    struct c300x_video *video = hub->video ? *hub->video : NULL;

    if (!video || !call || call->press_seq != 1 || call->display_other
        || !c300x_calls_confirmed_ring(&hub->calls, hub->ring_media_call, call->unit)) {
        return;
    }
    struct c300x_video_status status = {0};
    c300x_media_bridge_status(video, &status);
    if (!status.bridge_running || status.bridge_stop_in_progress || !status.ring_call_active
        || !status.ring_media_active || status.ring_hangup_requested || !status.picture_session
        || status.picture_session == hub->retired_ring_session) return;
    hub->ring_media_read = 1;
    if (!status.ring_audio_only) return;
    int index = c300x_outdoor_units_unique_caller(&hub->units, call->caller_where);
    if (index >= 0 && !strcmp(hub->units.items[index].id, call->unit)
        && c300x_unit_media_learn_ring_audio(hub->media_path, call->unit)) {
        hub->units.items[index].video = 0;
        notify_units(hub);
    }
}

/* An intercom frame; the station's own where is read for a start frame. */
static void intercom_frame(struct c300x_call_hub *hub, const char *frame, int gui)
{
    if (!hub->own_where[0] && hub->config != NULL && c300x_intercom_start_frame(frame))
        (void)c300x_station_own_where(C300X_CONF_XML_PATH, hub->own_where, sizeof(hub->own_where));
    c300x_intercom_frame(&hub->intercom, frame, gui, hub->own_where, c300x_monotonic_ms());
}

void c300x_call_hub_gui_frame(struct c300x_call_hub *hub, const char *frame)
{
    if (hub != NULL && frame != NULL) intercom_frame(hub, frame, 1);
}

static void apply_station_state(struct c300x_call_hub *hub, int code)
{
    struct c300x_call_media media;
    long long now = c300x_monotonic_ms();

    if (code > 0) revoke_dial(hub);
    c300x_station_quiet_state(&hub->quiet, hub->calls.station_state, code, now);
    media_state(hub, &media);
    c300x_calls_station(&hub->calls, &hub->sink, &media, code, now);
    c300x_intercom_station(&hub->intercom, code, now);
}

void c300x_call_hub_frame(struct c300x_call_hub *hub, const char *frame)
{
    char where[C300X_UNIT_WHERE_LEN];
    int code, open;

    if (hub != NULL) c300x_station_quiet_frame(&hub->quiet, frame, c300x_monotonic_ms());
    if (hub != NULL && c300x_door_frame_parse(frame, &open, where, sizeof(where))) {
        if (!hub->units.loaded) load_units(hub);
        door_frame(hub, frame, where, open);
        c300x_station_view_heard(hub->config, where);
        return;
    }
    if (hub != NULL && c300x_station_state_parse(frame, &code)) {
        apply_station_state(hub, code);
        scoped_call_state(hub);
        return;
    }
    if (hub == NULL || frame == NULL || strncmp(frame, "*8*", 3) != 0) {
        return;
    }
    if (!hub->units.loaded) {
        load_units(hub);
    }
    intercom_frame(hub, frame, 0);
    if (c300x_station_view_caller(frame, where, sizeof(where))) c300x_station_view_heard(hub->config, where);
    if (!hub->own_where[0] && hub->config != NULL && strncmp(frame, "*8*1#5#", 7) == 0)
        (void)c300x_station_own_where(C300X_CONF_XML_PATH, hub->own_where, sizeof(hub->own_where));
    struct c300x_outdoor_unit *unit = c300x_calls_frame(&hub->calls, &hub->sink, frame, hub->own_where, c300x_monotonic_ms());
    scoped_call_state(hub);
    media_frame(hub, frame, unit);
    ring_media(hub);
}

/* data with fields added before its closing brace; 1 when it does not fit. */
static int append_fields(const char *data, const char *fields, char *out, size_t out_len)
{
    size_t length = strlen(data);
    size_t used = 0;

    if (length < 2 || data[length - 1] != '}') {
        return 1;
    }
    out[0] = '\0';
    if (!c300x_appendf(out, out_len, &used, "%.*s%s%s}", (int)(length - 1), data, length > 2 ? "," : "", fields)) {
        return 1;
    }
    return 2;
}

/* data with ,"unit":...,"call_id":... added. */
static int decorate(const char *data, const char *unit, const char *call_id, char *out, size_t out_len)
{
    char fields[160];

    if (strstr(data, "\"unit\"") != NULL) {
        return 1;
    }
    snprintf(fields, sizeof(fields), "\"unit\":\"%s\",\"call_id\":%s%s%s", unit,
             call_id ? "\"" : "null", call_id ? call_id : "", call_id ? "\"" : "");
    return append_fields(data, fields, out, out_len);
}

/* A view frame's data with what the display shows, as the call table
 * resolved that frame: "shows" unit (with "shows_unit"), camera or unknown.
 * Then, as for every doorbell.view_requested, the current call's unit and id. */
static int view_fields(const struct c300x_call_hub *hub, const char *data, const char *raw,
                       const struct c300x_call *call, char *out, size_t out_len)
{
    char fields[192] = "";
    size_t used = 0;
    int shows = hub->calls.view_shows;

    if (strncmp(raw, "*8*1#5#", 7) == 0) {
        if (shows == C300X_VIEW_SHOWS_UNIT) {
            c300x_appendf(fields, sizeof(fields), &used, "\"shows\":\"unit\",\"shows_unit\":\"%s\"",
                          hub->calls.view_unit);
        } else {
            c300x_appendf(fields, sizeof(fields), &used, "\"shows\":\"%s\"",
                          shows == C300X_VIEW_SHOWS_CAMERA ? "camera" : "unknown");
        }
    }
    if (call != NULL && call->unit[0] != '\0' && strstr(data, "\"unit\"") == NULL) {
        c300x_appendf(fields, sizeof(fields), &used, "%s\"unit\":\"%s\",\"call_id\":\"%s\"",
                      used ? "," : "", call->unit, call->id);
    }
    return used ? append_fields(data, fields, out, out_len) : 1;
}

/* The ring's own data with its call's id, unit and attribution. */
static int ring_fields(const struct c300x_call *call, const char *data, char *out, size_t out_len)
{
    char fields[160];
    char unit[C300X_JSON_QUOTED_LEN(C300X_UNIT_WHERE_LEN)];

    if (strstr(data, "\"call_id\"") != NULL) {
        return 1;
    }
    snprintf(fields, sizeof(fields), "\"call_id\":\"%s\",\"unit\":%s,\"attribution\":\"%s\",\"press_seq\":%u", call->id,
             c300x_json_string_or_null(call->unit[0] != '\0' ? call->unit : NULL, unit, sizeof(unit)),
             call->attribution, call->press_seq);
    return append_fields(data, fields, out, out_len);
}

/* 'r' or 'v' for the agent's own event of its ring leg or its view, else 0. */
static int own_media(const char *data)
{
    return strcmp(data, C300X_VIDEO_EVENT_RING) == 0 ? 'r' : strcmp(data, C300X_VIDEO_EVENT_VIEW) == 0 ? 'v' : 0;
}

/* A media close of a view, not of the ring. The bus ends a ring call with
 * *8*3#1#, a view with *8*3#5#; its video off (*7*0*##) follows either and
 * ends no ring. */
static int closed_view(const char *data, int own)
{
    return own != 0 ? own == 'v' : data == NULL || strstr(data, "\"raw\":\"*8*3#1#") == NULL;
}

/* doorbell.media.closed with the kind of media that closed and its call. */
static int closed_fields(const struct c300x_call_hub *hub, const char *data, int own, char *out, size_t out_len)
{
    int view = closed_view(data, own);
    const struct c300x_call *call = c300x_calls_media_call(&hub->calls, view);
    char fields[80];

    snprintf(fields, sizeof(fields), "\"kind\":\"%s\",\"call_id\":%s%s%s", view ? "view" : "ring",
             call ? "\"" : "null", call ? call->id : "", call ? "\"" : "");
    return append_fields(data, fields, out, out_len);
}

static int hub_event(struct c300x_call_hub *hub, const char *type, const char *data, int own,
                     char *out, size_t out_len)
{
    long long now = c300x_monotonic_ms();
    char text[C300X_UNIT_WHERE_LEN * 2];
    struct c300x_call_media media;

    if (hub == NULL || type == NULL) {
        return 1;
    }
    if (!hub->units.loaded) {
        load_units(hub);
    }
    if (strcmp(type, "doorbell.pressed") == 0) {
        hub->camera_view = 0;
        if (!hub->own_where[0] && hub->config)
            (void)c300x_station_own_where(C300X_CONF_XML_PATH, hub->own_where, sizeof(hub->own_where));
        return ring_fields(c300x_calls_ring(&hub->calls, &hub->sink, now), data, out, out_len);
    }
    if (strcmp(type, "door_unlock.started") == 0 || strcmp(type, "door_unlock.ended") == 0) {
        c300x_json_string_field(data, "address", text, sizeof(text));
        int index = c300x_outdoor_units_find_lock(&hub->units, text);
        if (index < 0) {
            return 1;
        }
        const char *unit = hub->units.items[index].id;
        const struct c300x_call *call = c300x_calls_live_for_unit(&hub->calls, unit);
        return decorate(data, unit, call ? call->id : NULL, out, out_len);
    }
    if (strcmp(type, "doorbell.view_requested") == 0) {
        /* The ring answered: on the display or the app (*8*2#1#) or by the
         * agent's answer of its ring leg, which it gives Home Assistant
         * only. Its on-demand view answers no ring; a view frame (*8*1#5#)
         * opened its view already. */
        c300x_json_string_field(data, "raw", text, sizeof(text));
        if (own == 'r' || strncmp(text, "*8*2#1#", 7) == 0) {
            media_state(hub, &media);
            media.ha_answered |= own == 'r';
            c300x_calls_answer_seen(&hub->calls, &hub->sink, &media, now);
        }
        const struct c300x_call *call = c300x_calls_current(&hub->calls);
        return view_fields(hub, data, text, call, out, out_len);
    }
    if (strcmp(type, "doorbell.media.closed") == 0) {
        if (closed_view(data, own)) hub->camera_view = 0;
        return closed_fields(hub, data, own, out, out_len);
    }
    return 1;
}

int c300x_call_hub_event(struct c300x_call_hub *hub, const char *type, const char *data,
                         char *out, size_t out_len)
{
    int own = data != NULL ? own_media(data) : 0;
    int result = data != NULL ? hub_event(hub, type, own ? "{}" : data, own, out, out_len) : 1;
    scoped_call_state(hub);

    /* The media of the agent's own event stays in the agent. */
    if (result == 1 && own) {
        c300x_copy_string(out, out_len, "{}");
        return 2;
    }
    return result;
}

void c300x_call_hub_media_closed(struct c300x_call_hub *hub, const char *data, int station_holds_media)
{
    struct c300x_call_media media;
    int own = data != NULL ? own_media(data) : 0;
    int from_bus = data != NULL && strstr(data, "\"raw\"") != NULL;
    int view = closed_view(data, own);

    if (hub != NULL) {
        media_state(hub, &media);
        c300x_calls_media_closed(&hub->calls, &hub->sink, &media, view, station_holds_media, from_bus,
                                 c300x_monotonic_ms());
        scoped_call_state(hub);
    }
}

int c300x_call_hub_timeout_ms(struct c300x_call_hub *hub)
{
    long long now = c300x_monotonic_ms();
    int calls = c300x_calls_timeout_ms(&hub->calls, now);
    int intercom = c300x_intercom_timeout_ms(&hub->intercom, now);
    int keep = c300x_call_keepalive_timeout_ms(&hub->calls, now);
    int ask = c300x_openwebnet_post_timeout_ms(&hub->station_ask, now);

    if (ask < 0 && hub->config != NULL && hub->config->events_enabled
        && hub->calls.station_state == C300X_STATION_STATE_UNKNOWN) {
        ask = hub->quiet.ask_ms > now ? (int)(hub->quiet.ask_ms - now) : 0;
    }
    if (calls < 0 || (intercom >= 0 && intercom < calls)) calls = intercom;
    if (calls < 0 || (keep >= 0 && keep < calls)) calls = keep;
    return calls < 0 || (ask >= 0 && ask < calls) ? ask : calls;
}

static void tick(struct c300x_call_hub *hub)
{
    struct c300x_call_media media;

    media_state(hub, &media);
    c300x_calls_tick(&hub->calls, &hub->sink, &media, c300x_monotonic_ms());
    scoped_call_state(hub);
}

int c300x_call_hub_busy(struct c300x_call_hub *hub)
{
    struct c300x_call_media media;

    tick(hub);
    c300x_intercom_tick(&hub->intercom, c300x_monotonic_ms());
    media_state(hub, &media);
    return c300x_calls_current(&hub->calls) != NULL || media.ring_leg || media.external || media.agent
        || hub->intercom.phase == C300X_INTERCOM_RINGING || hub->intercom.phase == C300X_INTERCOM_ANSWERED;
}

const char *c300x_call_hub_quiet(struct c300x_call_hub *hub, long long now)
{
    return c300x_station_quiet_reason(&hub->quiet, hub->calls.station_state, now);
}

/* The question for the station's call state (*#8**35##), sent without
 * waiting: the station answers it on the monitor too, and the answer comes
 * as any change of the state does (c300x_call_hub_frame). Only while the
 * state is unknown, one at a time, and only with the UDP events
 * enabled. */
static int ask_station_state_now(struct c300x_call_hub *hub, long long now)
{
    if (hub->config == NULL || !hub->config->events_enabled
        || hub->calls.station_state != C300X_STATION_STATE_UNKNOWN) {
        return 0;
    }
    return c300x_openwebnet_post_start(&hub->station_ask, hub->config, "*#8**35##", now);
}

/* The station sends its call state on changes only: a call that began before
 * the agent started shows only when the agent asks. Asked once after the
 * start, again later while no answer came. */
static void ask_station_state_once(struct c300x_call_hub *hub, long long now)
{
    c300x_openwebnet_post_tick(&hub->station_ask, now);
    if (c300x_openwebnet_post_out(&hub->station_ask) || now < hub->quiet.ask_ms) return;
    hub->quiet.ask_ms = now + C300X_STATION_ASK_RETRY_MS;
    (void)ask_station_state_now(hub, now);
}

void c300x_call_hub_prepare(const struct c300x_call_hub *hub, struct pollfd *fd)
{
    c300x_openwebnet_post_prepare(&hub->station_ask, fd);
}

void c300x_call_hub_close(struct c300x_call_hub *hub)
{
    c300x_openwebnet_post_close(&hub->station_ask);
}

void c300x_call_hub_tick(struct c300x_call_hub *hub)
{
    long long now = c300x_monotonic_ms();
    ask_station_state_once(hub, now);
    if (c300x_calls_timeout_ms(&hub->calls, now) == 0) {
        tick(hub);
    }
    c300x_intercom_tick(&hub->intercom, now);
    if (c300x_call_keepalive_timeout_ms(&hub->calls, now) == 0) {
        struct c300x_call_media media;
        media_state(hub, &media);
        c300x_call_keepalive_run(&hub->calls, &media, hub->config, c300x_monotonic_ms());
    }
    /* Every loop: the ring leg's event wakes it once its INVITE is read. */
    ring_media(hub);
}

static void send_not_current(int client_fd, const struct c300x_calls *calls)
{
    const struct c300x_call *current = c300x_calls_current(calls);
    char body[160];

    snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"call_not_current\",\"current_call_id\":%s%s%s}\n",
             current ? "\"" : "null", current ? current->id : "", current ? "\"" : "");
    c300x_http_send_json(client_fd, 409, "Conflict", body);
}

/* A view ends as HA's stop button ends it; 1 when the request was answered with success. */
static int stop_view(int client_fd, const struct c300x_call_routes *routes)
{
    const char *error = "";
    char body[96];
    int result = 0;

    if (routes->video == NULL) {
        c300x_http_send_json(client_fd, 503, "Service Unavailable", "{\"ok\":false,\"error\":\"video_unavailable\"}\n");
        return 0;
    }
    if (routes->control == NULL) {
        c300x_video_stop(routes->video);
    } else {
        enum c300x_video_control_state state = c300x_video_control_run(
            routes->control, routes->video, C300X_VIDEO_CONTROL_STOP, 0, NULL, &result, &error);
        if (state == C300X_VIDEO_CONTROL_DEFERRED) {
            return 0;
        }
        if (state == C300X_VIDEO_CONTROL_REFUSED) {
            snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"%s\"}\n", error);
            c300x_http_send_json(client_fd, 503, "Service Unavailable", body);
            return 0;
        }
    }
    c300x_http_send_json(client_fd, 200, "OK", "{\"ok\":true}\n");
    return 1;
}

static void call_action(int client_fd, const struct c300x_call_routes *routes, const struct request *request,
                        const char *call_id, int answer, int capture)
{
    struct c300x_call_hub *hub = routes->hub;
    /* Checked before the operation starts, not when its result is answered. */
    int owns = routes->control != NULL && routes->control->worker.owner_fd == client_fd;
    const struct c300x_call *call = c300x_calls_find(&hub->calls, call_id);
    struct c300x_call_media media;
    const char *refused;
    char body[64];
    int done;

    if (!owns && !c300x_calls_is_current(&hub->calls, call_id)) {
        send_not_current(client_fd, &hub->calls);
        return;
    }
    if (!owns && capture) {
        char unit[C300X_UNIT_WHERE_LEN];
        int press;
        int scoped = c300x_json_string_field_checked(request->body, "unit", unit, sizeof(unit));
        if (scoped < 0 || (scoped && !unit[0])
            || c300x_json_int_field_checked(request->body, "press_seq", &press) != 1 || press <= 0) {
            c300x_http_send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_capture_press\"}\n");
            return;
        }
        /* Only the first answer may take ownership and later hang up. */
        if ((answer && (call == NULL || call->state != C300X_CALL_RINGING))
            || !c300x_calls_current_ring_press(&hub->calls, call_id, scoped ? unit : NULL, (unsigned int)press)) {
            send_not_current(client_fd, &hub->calls);
            return;
        }
    }
    if (call != NULL && call->view && answer) {
        c300x_http_send_json(client_fd, 409, "Conflict", "{\"ok\":false,\"error\":\"call_not_ringing\"}\n");
        return;
    }
    if (!owns && !answer && call != NULL) {
        /* A call the agent holds no leg of goes on: nothing reaches the station. */
        media_state(hub, &media);
        refused = c300x_calls_hangup_refusal(call, &media);
        if (refused != NULL) {
            snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"%s\"}\n", refused);
            c300x_http_send_json(client_fd, 409, "Conflict", body);
            return;
        }
    }
    hub->stopping = !answer;
    if (call != NULL && call->view) {
        done = stop_view(client_fd, routes);
    } else {
        done = answer ? c300x_http_doorbell_call_answer(client_fd, routes->control, routes->video, request)
                      : c300x_http_doorbell_call_hangup(client_fd, routes->control, routes->video);
    }
    if (done && answer) {
        c300x_calls_answered(&hub->calls, &hub->sink, call_id, "ha", c300x_monotonic_ms());
    } else if (done) {
        c300x_calls_end(&hub->calls, &hub->sink, call_id, "hangup", c300x_monotonic_ms());
    }
    hub->stopping = 0;
}

/* unit_index: the current ring call has no unit yet. */
#define UNIT_PENDING (-2)

/* The ring call whose caller frame may still name its unit: until the
 * default unit stands in for it, "current" is none of the units. */
static const struct c300x_call *pending_call(const struct c300x_call_hub *hub, long long now)
{
    const struct c300x_call *call = c300x_calls_current(&hub->calls);

    return call != NULL && !call->view && call->unit[0] == '\0' && strcmp(call->attribution, "pending") == 0
        && now - call->press_ms < C300X_CALLER_WAIT_MS ? call : NULL;
}

/* "current": the current call's unit, else the default one; UNIT_PENDING
 * while the ring call's unit is not known. */
static int unit_index(struct c300x_call_hub *hub, const char *unit_id, long long now)
{
    if (strcmp(unit_id, "current") == 0) {
        const struct c300x_call *call = c300x_calls_current(&hub->calls);
        int index = call != NULL ? c300x_outdoor_units_find_id(&hub->units, call->unit) : -1;
        if (index < 0 && pending_call(hub, now) != NULL) {
            return UNIT_PENDING;
        }
        return index >= 0 ? index : hub->units.default_index;
    }
    return c300x_outdoor_units_find_id(&hub->units, unit_id);
}

/* Nothing is sent: the request can be repeated once the caller frame or
 * the default unit named the call's unit, at the latest after retry_after_ms. */
static void send_unit_pending(int client_fd, const struct c300x_call_hub *hub, long long now)
{
    const struct c300x_call *call = pending_call(hub, now);
    long long wait = call != NULL ? call->press_ms + C300X_CALLER_WAIT_MS - now : 0;
    char body[160];

    snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"call_unit_pending\",\"call_id\":\"%s\",\"retry_after_ms\":%lld}\n",
             call != NULL ? call->id : "", wait > 0 ? wait : 1);
    c300x_http_send_json(client_fd, 409, "Conflict", body);
}

/* UNLOCK_STATION: the station's own lock, the door of its default unit. */
enum unlock_scope { UNLOCK_UNIT, UNLOCK_LIVE_CALL, UNLOCK_RECORDED_PRESS, UNLOCK_STATION };

/* The unit, lock and call of an unlock; zero when it was answered with an error. */
static int resolve_unlock(int client_fd, struct c300x_call_hub *hub, const struct request *request,
                          const char *unit_id, enum unlock_scope scope, struct c300x_unlock_resolved *resolved)
{
    long long now = c300x_monotonic_ms();
    int strict = scope == UNLOCK_LIVE_CALL || scope == UNLOCK_RECORDED_PRESS, press = 0;
    int index = scope == UNLOCK_STATION ? hub->units.default_index
        : strict ? c300x_outdoor_units_find_id(&hub->units, unit_id) : unit_index(hub, unit_id, now);

    memset(resolved, 0, sizeof(*resolved));
    if (index == UNIT_PENDING) {
        send_unit_pending(client_fd, hub, now);
        return 0;
    }
    if (index < 0) {
        c300x_http_send_json(client_fd, 404, "Not Found", "{\"ok\":false,\"error\":\"unknown_unit\"}\n");
        return 0;
    }
    if (scope != UNLOCK_STATION && (c300x_json_string_field_checked(request->body, "call_id", resolved->call_id,
                                        sizeof(resolved->call_id)) < 0 || (strict && !resolved->call_id[0]))) {
        c300x_http_send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_call_id\"}\n");
        return 0;
    }
    if (strict) {
        if (scope == UNLOCK_RECORDED_PRESS
            && (c300x_json_int_field_checked(request->body, "press_seq", &press) != 1 || press <= 0)) {
            c300x_http_send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_press_seq\"}\n");
            return 0;
        }
        tick(hub);
        int confirmed = scope == UNLOCK_RECORDED_PRESS
            ? c300x_calls_recorded_press_allowed(&hub->calls, resolved->call_id, unit_id, (unsigned int)press, now)
            : c300x_calls_confirmed_ring(&hub->calls, resolved->call_id, unit_id);
        if (!confirmed) {
            send_not_current(client_fd, &hub->calls);
            return 0;
        }
    } else if (resolved->call_id[0] != '\0'
        && !c300x_calls_unlock_allowed(&hub->calls, resolved->call_id, hub->units.items[index].id,
                                       now)) {
        send_not_current(client_fd, &hub->calls);
        return 0;
    }
    c300x_copy_string(resolved->unit, sizeof(resolved->unit), hub->units.items[index].id);
    c300x_copy_string(resolved->lock_where, sizeof(resolved->lock_where), hub->units.items[index].lock_where);
    return 1;
}

static void unlock(int client_fd, const struct c300x_call_routes *routes, const struct request *request,
                   const char *unit_id, enum unlock_scope scope)
{
    struct c300x_call_hub *hub = routes->hub;
    struct c300x_unlock_resolved own;
    const struct c300x_unlock_resolved *resolved = &own;
    char press[48], release[48], error[C300X_MAX_ERROR_LEN], body[768];
    char error_json[C300X_JSON_QUOTED_LEN(C300X_MAX_ERROR_LEN)];
    char lock_id[C300X_JSON_QUOTED_LEN(C300X_MAX_LOCK_ID_LEN)], name[C300X_JSON_QUOTED_LEN(C300X_MAX_LOCK_NAME_LEN)];

    /* Its command may be out already: a later pass opens the unit the first
     * one chose, whatever call is current by then. */
    if (routes->openwebnet != NULL && c300x_openwebnet_async_owns(routes->openwebnet)) {
        resolved = &hub->unlock;
    } else if (!resolve_unlock(client_fd, hub, request, unit_id, scope, &own)) {
        return;
    }
    snprintf(press, sizeof(press), "*8*19*%s##", resolved->lock_where);
    snprintf(release, sizeof(release), "*8*20*%s##", resolved->lock_where);
    if (!c300x_openwebnet_sequence(hub->config, press, hub->config->lock_release_delay_ms, release,
                                   error, sizeof(error))) {
        if (c300x_openwebnet_deferred()) {
            /* Kept only for the request whose command just started; one
             * that waits for the worker resolves again when its turn comes. */
            if (resolved == &own && routes->openwebnet != NULL && c300x_openwebnet_async_owns(routes->openwebnet)) {
                hub->unlock = own;
            }
            return;
        }
        snprintf(body, sizeof(body), "{\"ok\":false,\"error\":%s}\n",
                 c300x_json_string(error, error_json, sizeof(error_json)));
        c300x_http_send_json(client_fd, 502, "Bad Gateway", body);
        return;
    }
    const char *call_id = resolved->call_id;
    if (scope == UNLOCK_STATION) {
        snprintf(body, sizeof(body), "{\"ok\":true,\"lock_id\":%s,\"name\":%s,\"unit\":\"%s\",\"lock_where\":\"%s\"}\n",
                 c300x_json_string(hub->config->lock_id, lock_id, sizeof(lock_id)),
                 c300x_json_string(hub->config->lock_name, name, sizeof(name)), resolved->unit, resolved->lock_where);
    } else {
        snprintf(body, sizeof(body), "{\"ok\":true,\"unit\":\"%s\",\"lock_where\":\"%s\",\"call_id\":%s%s%s}\n",
                 resolved->unit, resolved->lock_where, call_id[0] ? "\"" : "null", call_id, call_id[0] ? "\"" : "");
    }
    c300x_http_send_json(client_fd, 200, "OK", body);
}

/* POST /api/v1/locks/{id}/actions/unlock; zero for any other request. The
 * station has one lock, config's lock_id. */
static int station_lock(int client_fd, const struct c300x_call_routes *routes, const struct request *request)
{
    static const char prefix[] = "/api/v1/locks/";
    const char *id, *suffix;
    size_t id_len;

    if (strcmp(request->method, "POST") != 0 || strncmp(request->path, prefix, sizeof(prefix) - 1) != 0) {
        return 0;
    }
    id = request->path + sizeof(prefix) - 1;
    suffix = strstr(id, "/actions/unlock");
    if (suffix == NULL || suffix[15] != '\0') {
        return 0;
    }
    id_len = (size_t)(suffix - id);
    if (id_len >= C300X_MAX_LOCK_ID_LEN) {
        c300x_http_send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_lock_id\"}\n");
    } else if (strlen(routes->hub->config->lock_id) != id_len || strncmp(id, routes->hub->config->lock_id, id_len) != 0) {
        c300x_http_send_json(client_fd, 404, "Not Found", "{\"ok\":false,\"error\":\"unknown_lock\"}\n");
    } else {
        if (!routes->hub->units.loaded) load_units(routes->hub);
        unlock(client_fd, routes, request, "", UNLOCK_STATION);
    }
    return 1;
}

/* "intercom" as the last field of the calls answer. */
static int add_intercom(const struct c300x_call_hub *hub, char *body, size_t body_len)
{
    char call[320];
    size_t used = strlen(body);

    if (used < 2 || strcmp(body + used - 2, "}\n") != 0
        || !c300x_intercom_json(&hub->intercom, c300x_monotonic_ms(), call, sizeof(call))) {
        return 0;
    }
    used -= 2;
    return c300x_appendf(body, body_len, &used, ",\"intercom\":%s}\n", call);
}

/* The segment of path after prefix up to suffix, which ends the path. */
static int path_segment(const char *path, const char *prefix, const char *suffix, char *out, size_t out_len)
{
    size_t prefix_len = strlen(prefix);
    size_t suffix_len = strlen(suffix);
    size_t length = strlen(path);

    if (strncmp(path, prefix, prefix_len) != 0 || length <= prefix_len + suffix_len
        || strcmp(path + length - suffix_len, suffix) != 0) {
        return 0;
    }
    length -= prefix_len + suffix_len;
    if (length >= out_len || memchr(path + prefix_len, '/', length) != NULL) {
        out[0] = '\0';
        return 1;
    }
    memcpy(out, path + prefix_len, length);
    out[length] = '\0';
    return 1;
}

/* The ring's own media answers a video request, whatever unit it names. */
static int ring_media_answers(const struct c300x_call_routes *routes)
{
    struct c300x_video_status status;

    c300x_video_status(routes->video, &status);
    return status.ring_call_active || status.ring_media_active;
}

static void video_activate(int client_fd, const struct c300x_call_routes *routes, const struct request *request)
{
    char unit_id[C300X_UNIT_WHERE_LEN] = "";
    struct c300x_call_hub *hub = routes->hub;
    long long now = c300x_monotonic_ms();
    const struct c300x_video_control *control = routes->control;

    /* Its activation is out already: a later pass takes the unit the first
     * one chose, whatever call is current by then. */
    if (control != NULL && control->worker.owner_fd == client_fd && control->job.op == C300X_VIDEO_CONTROL_ACTIVATE) {
        c300x_http_doorbell_video_activate(client_fd, routes->control, routes->video, request,
                                           control->job.where[0] != '\0' ? control->job.where : NULL);
        return;
    }
    int checked = c300x_json_string_field_checked(request->body, "unit", unit_id, sizeof(unit_id));
    /* Without a unit: the current call's, else the default. */
    int index = unit_index(hub, checked > 0 ? unit_id : "current", now);
    /* Without video the request is answered video_unavailable. */
    int ring = routes->video == NULL || ring_media_answers(routes);

    if (checked >= 0 && index == UNIT_PENDING) {
        if (!ring) {
            send_unit_pending(client_fd, hub, now);
            return;
        }
        index = hub->units.default_index;
    }
    if (checked < 0 || index < 0) {
        c300x_http_send_json(client_fd, 404, "Not Found", "{\"ok\":false,\"error\":\"unknown_unit\"}\n");
        return;
    }
    const struct c300x_call *call = c300x_calls_current(&hub->calls);
    int scoped = checked > 0 && strcmp(unit_id, "current") != 0;
    if (scoped && ((call != NULL && !call->view) || (routes->video != NULL && ring))
        && (call == NULL || !c300x_calls_confirmed_ring(&hub->calls, call->id, unit_id))) {
        c300x_http_send_json(client_fd, 409, "Conflict", "{\"ok\":false,\"error\":\"call_not_current\"}\n");
        return;
    }
    /* A station-path start beside a running session or a requested unit:
     * its target as the status names it, which keeps or takes over. */
    char selected[C300X_MEDIA_TARGET_LEN], standard[C300X_MEDIA_DEVADDR_LEN];
    c300x_station_view_unit(hub->config, standard, sizeof(standard));
    if (checked == 0 && (call == NULL || call->view) && !ring
        && c300x_media_unit_station_target(standard, selected, sizeof(selected))) {
        c300x_http_doorbell_video_activate(client_fd, routes->control, routes->video, request, selected);
        return;
    }
    /* The ring's media shows its caller whatever unit is asked; a view does
     * not. On demand a named unit is dialed itself: the default unit by the
     * station's default address, another by its full address.
     * Only a start that names no unit takes the
     * station path's own choice, which may be a fallback. */
    const char *where = hub->units.items[index].where;
    c300x_station_view_default(hub->config, standard, sizeof(standard));
    const char *dial = index == hub->units.default_index ? standard : where;
    char address[C300X_MEDIA_DIAL_LEN];
    if (!ring && (!c300x_outdoor_unit_viewable(&hub->units, index)
                  || (scoped && !c300x_media_dial_address(dial, address)))) {
        c300x_http_send_json(client_fd, 409, "Conflict", "{\"ok\":false,\"error\":\"unit_video_unsupported\"}\n");
        return;
    }
    c300x_http_doorbell_video_activate(client_fd, routes->control, routes->video, request,
                                       index != hub->units.default_index ? where : scoped ? standard : NULL);
}

int c300x_http_calls_route(int client_fd, const struct c300x_call_routes *routes, const struct request *request)
{
    struct c300x_call_hub *hub = routes->hub;
    char segment[REQUEST_CALL_ID_LEN];
    char body[4096];
    struct c300x_call_media media;
    int get = strcmp(request->method, "GET") == 0;
    int post = strcmp(request->method, "POST") == 0;

    if (c300x_http_scoped_snapshot(client_fd, hub->config, request)
        || c300x_http_cameras(client_fd, routes, request)
        || c300x_http_intercom_route(client_fd, routes, request)) return 1;
    if (post && hub->config) {
        if (path_segment(request->path, "/api/v1/intercom/calls/", "/actions/hangup", segment, sizeof(segment))) {
            c300x_http_intercom_hangup(client_fd, routes, segment);
            return 1;
        }
        if (!strcmp(request->path, "/api/v1/intercom/actions/hangup")) {
            c300x_http_intercom_hangup(client_fd, routes, NULL);
            return 1;
        }
    }
    if (post && strcmp(request->path, UNITS_PREFIX "current/actions/unlock") == 0
        && (c300x_media_camera_selected() || hub->camera_view)
        && !(routes->openwebnet && c300x_openwebnet_async_owns(routes->openwebnet))) {
        c300x_http_send_json(client_fd, 409, "Conflict", "{\"ok\":false,\"error\":\"camera_has_no_lock\"}\n");
        return 1;
    }
    if (strcmp(request->path, "/api/v1/outdoor-units") == 0 && get) {
        char *units = malloc(C300X_OUTDOOR_UNITS_JSON_SIZE);
        load_units(hub);
        /* Sized for the worst case: a unit list that does not fit is a bug. */
        int video_enabled = hub->config && hub->config->video_enabled && routes->video != NULL;
        unsigned station = 0, fixed = 0;
        if (video_enabled) c300x_media_dial_views(hub->config, &hub->units, &station, &fixed);
        if (units == NULL || !c300x_outdoor_units_json(&hub->units, &hub->doors, c300x_monotonic_ms(), station, fixed, units,
                                                       C300X_OUTDOOR_UNITS_JSON_SIZE)) {
            c300x_http_send_json(client_fd, 500, "Internal Server Error", "{\"ok\":false,\"error\":\"out_of_memory\"}\n");
        } else {
            c300x_http_send_json(client_fd, 200, "OK", units);
        }
        free(units);
        return 1;
    }
    if (strcmp(request->path, "/api/v1/calls") == 0 && get) {
        if (!hub->units.loaded) load_units(hub);
        /* While no call state was seen since the agent started, the first
         * request makes sure the station is asked; its answer comes later. */
        if (!hub->station_asked && hub->calls.station_state == C300X_STATION_STATE_UNKNOWN) {
            (void)ask_station_state_now(hub, c300x_monotonic_ms());
            hub->station_asked = 1;
        }
        tick(hub);
        media_state(hub, &media);
        if (!c300x_calls_json(&hub->calls, &media, c300x_monotonic_ms(), body, sizeof(body))
            || !add_intercom(hub, body, sizeof(body))) {
            c300x_copy_string(body, sizeof(body), "{\"ok\":false,\"error\":\"response_too_large\"}\n");
        }
        c300x_http_send_json(client_fd, 200, "OK", body);
        return 1;
    }
    if (strcmp(request->path, "/api/v1/video/doorbell/actions/activate") == 0 && post) {
        if (!hub->units.loaded) load_units(hub);
        video_activate(client_fd, routes, request);
        return 1;
    }
    int answer_capture = post && path_segment(request->path, CALLS_PREFIX, "/actions/answer-capture", segment, sizeof(segment));
    int hangup_capture = !answer_capture && post
        && path_segment(request->path, CALLS_PREFIX, "/actions/hangup-capture", segment, sizeof(segment));
    int answer = answer_capture || (!hangup_capture && post
        && path_segment(request->path, CALLS_PREFIX, "/actions/answer", segment, sizeof(segment)));
    int hangup = hangup_capture || (!answer && post
        && path_segment(request->path, CALLS_PREFIX, "/actions/hangup", segment, sizeof(segment)));
    if (answer || hangup) {
        if (segment[0] == '\0') {
            c300x_http_send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_call_id\"}\n");
        } else {
            call_action(client_fd, routes, request, segment, answer, answer_capture || hangup_capture);
        }
        return 1;
    }
    if (hub->config != NULL && station_lock(client_fd, routes, request)) {
        return 1;
    }
    enum unlock_scope scope = UNLOCK_UNIT;
    if (post && path_segment(request->path, UNITS_PREFIX, "/actions/unlock-recorded-ring", segment, sizeof(segment))) {
        scope = UNLOCK_RECORDED_PRESS;
    } else if (post && path_segment(request->path, UNITS_PREFIX, "/actions/unlock-call", segment, sizeof(segment))) {
        scope = UNLOCK_LIVE_CALL;
    }
    if (scope != UNLOCK_UNIT
        || (post && path_segment(request->path, UNITS_PREFIX, "/actions/unlock", segment, sizeof(segment)))) {
        if (!hub->units.loaded) load_units(hub);
        unlock(client_fd, routes, request, segment, scope);
        return 1;
    }
    return 0;
}
