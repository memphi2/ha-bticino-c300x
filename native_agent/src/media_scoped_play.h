/* Private RTSP setup, included after the media lifecycle helpers. */
static void scoped_stop_locked(void) {
    stop_media_session_locked(false, false);
    /* An incoming ring can own the video object's status while we join the
     * old SIP threads. Only the old dialog's resources were ours. */
    pthread_mutex_lock(&g_bridge.mutex);
    view_guests_end_locked(&g_bridge);
    if (!g_bridge.ring_call_active && !g_bridge.home_call_started)
        c300x_video_bridge_media_stopped(g_bridge.video);
    pthread_mutex_unlock(&g_bridge.mutex);
}

/* The registration owns one SIP dialog. Never join or retarget another
 * dialog, open the station-wide relay, or hand this socket to a ring. */
static int scoped_play(struct c300x_scoped_view *v, int fd, char *reason) {
    media_bridge_t *b = &g_bridge;
    char where[C300X_MEDIA_DEVADDR_LEN];
    int tvcc = c300x_media_target_decode(v->target, where, sizeof(where));
    pthread_mutex_lock(&media_lifecycle_mutex);
    bool free_station = !c300x_video_refuse_fixed_start(b->video);
    pthread_mutex_lock(&b->mutex);
    bool ok = free_station && tvcc >= 0 && b->running && !b->scoped_call_busy && !b->scoped_owner && !b->stop_in_progress
        && !doorbell_media_session_active_locked(b) && !ring_call_active_locked(b) && !home_call_active_locked(b)
        && rtsp_physical_client_count_locked(b) == 1 && b->media_generation == v->generation;
    bool available = false;
    for (size_t i = 0; ok && i < C300X_VIDEO_RING_PREVIEW_MAX_RTSP_CLIENTS; ++i) {
        rtsp_client_slot_t *s = &b->rtsp_clients[i];
        if (s->active && !s->parked && s->fd == fd && s->source_bound && s->video_id == v->owner) available = true;
    }
    ok = available && c300x_media_unit_claim(v->target);
    if (ok) {
        b->scoped_owner = v->owner;
        c300x_audio_out_reset(&b->scoped_audio_out);
        c300x_audio_out_reset(&b->rtsp_audio_out); /* The station clients that join it. */
        b->scoped_snapshot_generation = v->generation;
        strcpy(b->scoped_snapshot_path, v->path);
        snprintf(b->scoped_where, sizeof(b->scoped_where), "%s", where);
        snprintf(b->scoped_unit_dial, sizeof(b->scoped_unit_dial), "%s", v->unit_dial);
        b->media_starting = true;
        view_dialed_locked(b, v->unit_dial[0] ? v->unit_dial : where, tvcc);
        b->relay_stop = false;
        b->ondemand_video_seen = false;
        c300x_media_session_guard_clear(&b->ondemand_guard);
    } else {
        strcpy(reason, b->media_generation != v->generation ? "scoped_generation_revoked" : "scoped_busy");
    }
    pthread_mutex_unlock(&b->mutex);
    if (ok) {
        c300x_video_bridge_media_starting(b->video);
        ondemand_video_wait_t wait = {b, v->generation};
        bool sip = ondemand_sip_setup(b, v->generation, v->unit_dial[0] ? v->unit_dial : where, tvcc);
        ok = sip && wait_for_ondemand_video(&wait, 3000) == 1;
        pthread_mutex_lock(&b->mutex);
        ok = ok && !b->relay_stop && !b->ring_call_active && b->media_generation == v->generation;
        if (ok) {
            b->media_active = true;
            b->media_starting = false;
            b->picture_session++;
            snprintf(b->source_id, sizeof(b->source_id), "%s", strchr(v->target, '_') ? v->target : "");
        } else if (b->media_generation != v->generation || b->relay_stop || b->ring_call_active) {
            strcpy(reason, "scoped_generation_revoked");
        } else if (!sip && strcmp(b->ondemand_sip_fail, "sdp_unusable")) {
            snprintf(reason, C300X_SCOPED_REASON_LEN, "scoped_sip_%.*s",
                     (int)sizeof(b->ondemand_sip_fail) - 1, b->ondemand_sip_fail);
        } else {
            strcpy(reason, sip ? "scoped_video_timeout" : "scoped_sdp_unusable");
        }
        pthread_mutex_unlock(&b->mutex);
        if (ok) {
            c300x_video_bridge_media_started(b->video, false);
            c300x_view_start_ok(C300X_VIEW_START_FIXED, strchr(v->target, '_') ? "" : v->unit_dial[0] ? v->unit_dial : where);
            view_announce(b, true);
        } else {
            /* A start that lost its view to a ring or a stop did not fail. */
            if (strcmp(reason, "scoped_generation_revoked"))
                c300x_view_start_fixed_failed(reason, v->unit_dial[0] ? v->unit_dial : where);
            scoped_stop_locked();
        }
    }
    pthread_mutex_unlock(&media_lifecycle_mutex);
    v->playing = ok;
    return ok;
}

static void scoped_close(unsigned long owner) {
    pthread_mutex_lock(&media_lifecycle_mutex);
    pthread_mutex_lock(&g_bridge.mutex);
    bool own = g_bridge.scoped_owner == owner;
    pthread_mutex_unlock(&g_bridge.mutex);
    if (own) scoped_stop_locked();
    pthread_mutex_unlock(&media_lifecycle_mutex);
}

