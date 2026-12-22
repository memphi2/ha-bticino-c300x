#ifndef C300X_MEDIA_BRIDGE_H
#define C300X_MEDIA_BRIDGE_H

#include <stdbool.h>

#include "c300x_agent.h"

struct c300x_video;
struct c300x_video_status;

bool c300x_media_bridge_start(
    const struct c300x_config *config,
    struct c300x_video *video
);
void c300x_media_bridge_stop(struct c300x_video *video);
bool c300x_media_ring_receiver_start(
    const struct c300x_config *config,
    struct c300x_video *video
);
void c300x_media_ring_receiver_stop(struct c300x_video *video);
bool c300x_media_home_call_start(
    const struct c300x_config *config,
    struct c300x_video *video,
    int duration_seconds
);
void c300x_media_home_call_stop(struct c300x_video *video);
void c300x_media_session_stop(struct c300x_video *video);
/* A start for target keeps the running session (session_keeps_locked). */
int c300x_media_session_keeps(const char *target);
void c300x_media_session_stop_after_rtsp_disconnect(struct c300x_video *video);
void c300x_media_session_note_explicit_activate(struct c300x_video *video);
bool c300x_media_session_stop_in_progress(const struct c300x_video *video);
void c300x_media_scoped_call_state(bool busy, const char *ring_id, unsigned int press,
                                  const char *preview_id, const char *preview_unit);
void c300x_media_scoped_view_seen(const char *where);
unsigned char *c300x_media_scoped_snapshot(const char *path, const char *where, const char *dial,
                                            size_t *len, unsigned long *generation);
/* ring_high: 1 or 0 for the High or Low the running ring started with, -1
 * while no ring's media runs or its choice is not known yet. */
unsigned char *c300x_media_ring_high_snapshot(size_t *len, unsigned long *generation, bool *unattributed,
                                              int *ring_high);
bool c300x_media_session_keepalive(struct c300x_video *video, bool audio);
bool c300x_media_session_resume_parked_rtsp(struct c300x_video *video, bool audio);
/* A view of the agent's own without a client, and its end (only while no
 * client joined it and it is still that view). */
bool c300x_media_own_view_start(struct c300x_video *video, unsigned long *generation);
void c300x_media_own_view_stop(struct c300x_video *video, unsigned long generation);
bool c300x_media_ring_call_answer(struct c300x_video *video);
void c300x_media_ring_call_hangup(struct c300x_video *video);
bool c300x_media_talkback_running(const struct c300x_video *video);
bool c300x_media_ring_talkback_peer_ready(const struct c300x_video *video, int client_fd);
bool c300x_media_ring_call_active(const struct c300x_video *video);
void c300x_media_bridge_status(const struct c300x_video *video, struct c300x_video_status *status);

#endif
