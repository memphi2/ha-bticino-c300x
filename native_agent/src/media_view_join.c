#include "media_view_join.h"

#include "media_scoped.h"
#include "station_view_unit.h"
#include <stdio.h>
#include <string.h>

static bool view_of(const char *target, const char *dial, struct c300x_media_view *view)
{
    char where[C300X_MEDIA_DEVADDR_LEN];
    view->tvcc = c300x_media_target_decode(target, where, sizeof(where));
    snprintf(view->dial, sizeof(view->dial), "%s", dial && dial[0] ? dial : where);
    return view->tvcc >= 0;
}

bool c300x_view_for_path(const struct c300x_config *config, const char *bound, const char *uri,
                         struct c300x_media_view *view)
{
    char target[C300X_MEDIA_TARGET_LEN], dial[C300X_MEDIA_DEVADDR_LEN];
    if (!config || !uri) return false;
    if (bound) return c300x_scoped_resolve(config, bound, target, dial) && view_of(target, dial, view);
    if (!strstr(uri, "/doorbell") || strstr(uri, "/doorbell-recorder")) return false;
    c300x_station_view_unit(config, dial, sizeof(dial));
    c300x_media_unit_station(dial, target, sizeof(target));
    return view_of(target, NULL, view);
}

int view_status_locked(const media_bridge_t *b, struct c300x_media_view *view, int *fixed)
{
    if (!b->running || b->stop_in_progress || b->relay_stop || b->ring_call_active || b->home_call_started
        || b->home_call_active || (!b->media_active && !b->media_starting) || !b->view.dial[0]) return 0;
    *view = b->view;
    *fixed = b->scoped_owner != 0;
    return 1;
}

/* The one notion of the same view: what the running view dials, and how. */
static bool same_view(const struct c300x_media_view *running, const struct c300x_media_view *view)
{
    return running->tvcc == view->tvcc && !strcmp(running->dial, view->dial);
}

int session_keeps_locked(const media_bridge_t *b, const char *target)
{
    struct c300x_media_view view, running;
    int fixed;
    if (view_status_locked(b, &running, &fixed)) return view_of(target, NULL, &view) && same_view(&running, &view);
    return !c300x_media_unit_other(target);
}

bool view_station_joins_locked(const media_bridge_t *b)
{
    struct c300x_media_view running;
    char target[C300X_MEDIA_TARGET_LEN], standard[C300X_MEDIA_DEVADDR_LEN];
    int fixed;
    if (!b->config || !view_status_locked(b, &running, &fixed) || !fixed) return false;
    c300x_station_view_unit(b->config, standard, sizeof(standard));
    return c300x_media_unit_station_target(standard, target, sizeof(target))
        && session_keeps_locked(b, target);
}

int view_join_locked(const media_bridge_t *b, bool bound, const struct c300x_media_view *view)
{
    struct c300x_media_view running;
    int fixed;
    if (!view_status_locked(b, &running, &fixed)) return 0;
    bool same = same_view(&running, view);
    if (!same) return b->scoped_owner || bound ? C300X_VIEW_OTHER : 0;
    if (b->scoped_owner) return C300X_VIEW_JOIN_FIXED;
    return bound ? C300X_VIEW_JOIN_SHARED : 0;
}

void view_joined_locked(media_bridge_t *b, int slot, int join, bool fixed)
{
    rtsp_client_slot_t *s = &b->rtsp_clients[slot];
    s->unit_view = join == C300X_VIEW_JOIN_SHARED;
    s->view_guest = join == C300X_VIEW_JOIN_FIXED;
    s->fixed_guest = s->view_guest && fixed;
}

bool view_fixed_room_locked(media_bridge_t *b, int *evicted)
{
    if (!b->media_active && !b->media_starting && !b->stop_in_progress && !b->ring_call_active
        && !b->home_call_started && !b->home_call_active && !c300x_rtsp_client_slots_active_count(b->rtsp_clients))
        while (c300x_rtsp_client_slots_evict_parked(b->rtsp_clients)) ++*evicted;
    return c300x_rtsp_client_slots_physical_count(b->rtsp_clients) == 0;
}

bool view_wants_audio_locked(const media_bridge_t *b, int joined, const char *uri)
{
    if (joined == C300X_VIEW_JOIN_SHARED) {
        for (size_t i = 0; i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; ++i) {
            const rtsp_client_slot_t *s = &b->rtsp_clients[i];
            if (s->active && s->fd >= 0 && !s->parked && s->described && !s->unit_view) return s->audio_enabled;
        }
        return true;
    }
    return !strstr(uri, "/doorbell-video") && !strstr(uri, "/doorbell-recorder") && (joined || strstr(uri, "/doorbell"));
}

const char *view_refusal_locked(const media_bridge_t *b, int join)
{
    if (join < 0) return "view_other_unit";
    return c300x_rtsp_client_slots_physical_count(b->rtsp_clients) >= (int)C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS
        ? "client_capacity" : "view_busy";
}

void view_dialed_locked(media_bridge_t *b, const char *dial, int tvcc)
{
    snprintf(b->view.dial, sizeof(b->view.dial), "%s", dial);
    b->view.tvcc = tvcc;
}

int view_unit_clients_locked(const media_bridge_t *b)
{
    int count = 0;
    for (size_t i = 0; i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; ++i) {
        const rtsp_client_slot_t *s = &b->rtsp_clients[i];
        count += s->active && s->fd >= 0 && !s->parked && (s->source_bound || s->unit_view || s->fixed_guest);
    }
    return count;
}

void view_guests_end_locked(media_bridge_t *b)
{
    for (size_t i = 0; i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; ++i) {
        rtsp_client_slot_t *s = &b->rtsp_clients[i];
        if (s->active && s->view_guest && s->fd >= 0) {
            s->parked = true;
            shutdown(s->fd, SHUT_RDWR);
        }
    }
}

void view_announce(media_bridge_t *b, bool running)
{
    pthread_mutex_lock(&b->mutex);
    bool send = running || b->view_announced;
    b->view_announced = running;
    pthread_mutex_unlock(&b->mutex);
    if (send) c300x_video_dispatch_event(b->video, C300X_VIEW_CHANGED_EVENT, "{}", 0);
}

bool view_unwatched_locked(const media_bridge_t *b) {
    return b->media_active && !b->scoped_owner && c300x_rtsp_client_slots_active_count(b->rtsp_clients) == 0;
}

bool view_unwatched_after_ring_locked(const media_bridge_t *b) {
    if (!b->media_active || b->scoped_owner) return false;
    for (size_t index = 0; index < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; index++) {
        const rtsp_client_slot_t *slot = &b->rtsp_clients[index];
        if (slot->active && slot->fd >= 0 && !slot->parked && slot->played) return false;
    }
    return true;
}

bool view_last_viewer_left_locked(const media_bridge_t *b) {
    return view_unwatched_locked(b) && !b->ring_call_active && !b->ring_media_active;
}
