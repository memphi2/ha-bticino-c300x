/* Stands in for the media bridge in whole-agent tests: every operation is
 * written to media.log. In the working directory, a file "hold" holds the
 * session stop, "hold-activate" holds an activation, and "ring" reports a
 * ring call as active. */
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <unistd.h>

#include "../src/media_bridge.h"
#include "../src/media_unit.h"
#include "../src/video_rtsp.h"

static void note(const char *text)
{
    int fd = open("media.log", O_WRONLY | O_CREAT | O_APPEND, 0600);

    if (fd >= 0) {
        if (write(fd, text, strlen(text)) < 0) {
        }
        close(fd);
    }
}

bool c300x_media_bridge_start(const struct c300x_config *config, struct c300x_video *video)
{
    (void)config;
    (void)video;
    return true;
}

/* This bridge has no source-bound RTSP client to revoke. */
void c300x_media_scoped_call_state(bool busy, const char *ring_id, unsigned int press,
                                  const char *preview_id, const char *preview_unit)
{
    (void)preview_id;
    (void)preview_unit;
    (void)busy;
    (void)ring_id;
    (void)press;
}

void c300x_media_scoped_view_seen(const char *where)
{
    (void)where;
}

unsigned char *c300x_media_scoped_snapshot(const char *path, const char *where, const char *dial,
                                            size_t *len, unsigned long *generation)
{
    (void)path;
    (void)where;
    (void)dial;
    (void)len;
    (void)generation;
    return NULL;
}

unsigned char *c300x_media_ring_high_snapshot(size_t *len, unsigned long *generation, bool *unattributed,
                                              int *ring_high)
{
    (void)len;
    (void)generation;
    *unattributed = false;
    *ring_high = -1;
    return NULL;
}

void c300x_media_bridge_stop(struct c300x_video *video)
{
    (void)video;
    note("bridge_stop\n");
}

bool c300x_media_ring_receiver_start(const struct c300x_config *config, struct c300x_video *video)
{
    (void)config;
    (void)video;
    return true;
}

void c300x_media_ring_receiver_stop(struct c300x_video *video)
{
    (void)video;
}

bool c300x_media_home_call_start(const struct c300x_config *config, struct c300x_video *video, int duration_seconds)
{
    char line[48];

    (void)config;
    (void)video;
    snprintf(line, sizeof(line), "home_start %d\n", duration_seconds);
    note(line);
    return true;
}

void c300x_media_home_call_stop(struct c300x_video *video)
{
    (void)video;
    note("home_stop\n");
}

/* No view runs here: a start keeps only its own unit's session. */
int c300x_media_session_keeps(const char *target)
{
    return !c300x_media_unit_other(target);
}

void c300x_media_session_stop(struct c300x_video *video)
{
    (void)video;
    note("stop begin\n");
    while (access("hold", F_OK) == 0) {
        usleep(20000);
    }
    note("stop end\n");
}

void c300x_media_session_stop_after_rtsp_disconnect(struct c300x_video *video)
{
    (void)video;
}

void c300x_media_session_note_explicit_activate(struct c300x_video *video)
{
    (void)video;
    note("activate\n");
    while (access("hold-activate", F_OK) == 0) {
        usleep(20000);
    }
}

bool c300x_media_session_stop_in_progress(const struct c300x_video *video)
{
    (void)video;
    return false;
}

bool c300x_media_session_keepalive(struct c300x_video *video, bool audio)
{
    (void)video;
    (void)audio;
    return false;
}

bool c300x_media_session_resume_parked_rtsp(struct c300x_video *video, bool audio)
{
    (void)video;
    (void)audio;
    return false;
}

bool c300x_media_own_view_start(struct c300x_video *video, unsigned long *generation)
{
    (void)video;
    *generation = 0;
    return false;
}

void c300x_media_own_view_stop(struct c300x_video *video, unsigned long generation)
{
    (void)video;
    (void)generation;
}

bool c300x_media_ring_call_answer(struct c300x_video *video)
{
    (void)video;
    note("answer\n");
    return false;
}

void c300x_media_ring_call_hangup(struct c300x_video *video)
{
    c300x_media_session_stop(video);
}

bool c300x_media_talkback_running(const struct c300x_video *video)
{
    (void)video;
    return false;
}

bool c300x_media_ring_talkback_peer_ready(const struct c300x_video *video, int client_fd)
{
    struct sockaddr_storage peer;
    socklen_t size = sizeof(peer);
    return video != NULL && getpeername(client_fd, (struct sockaddr *)&peer, &size) == 0
        && access("talkback-ready", F_OK) == 0;
}

bool c300x_media_ring_call_active(const struct c300x_video *video)
{
    (void)video;
    return false;
}

void c300x_media_bridge_status(const struct c300x_video *video, struct c300x_video_status *status)
{
    (void)video;
    status->ring_call_active = access("ring", F_OK) == 0;
}
