#ifndef C300X_LIVECAM_PLAYER_H
#define C300X_LIVECAM_PLAYER_H

#include "command_job.h"
#include "livecam_feed.h"

#include <stdlib.h>

/* A pipe counts in pages: a unit is written only with two of them to spare. */
#define C300X_LIVECAM_PIPE_SLACK 8192

/* The station's own decoder and video sink, fed H.264 through a pipe. */
struct c300x_livecam_player {
    struct c300x_command_job job;
    int fd;            /* the pipe's end the agent writes to */
    int pipe_size;
    int resync;        /* pictures are left out until a key frame went in whole */
    unsigned key_frames;
    unsigned long dropped;
    struct c300x_livecam_feed feed;
};

/* A path of the station, or its stand-in from the agent's environment. */
static inline const char *c300x_livecam_path(const char *name, const char *fallback)
{
    const char *value = getenv(name);
    return value != NULL && value[0] != '\0' ? value : fallback;
}

void c300x_livecam_player_init(struct c300x_livecam_player *player);
int c300x_livecam_player_available(void);
int c300x_livecam_player_start(struct c300x_livecam_player *player);
int c300x_livecam_player_running(const struct c300x_livecam_player *player);
/* One H.264 unit, as the RTP reader hands it on; the context is the player
 * (livecam_feed.c). */
void c300x_livecam_player_unit(void *context, const unsigned char *nal, size_t len);
int c300x_livecam_player_prepare(const struct c300x_livecam_player *player, struct pollfd *fd);
void c300x_livecam_player_tick(struct c300x_livecam_player *player);
void c300x_livecam_player_stop(struct c300x_livecam_player *player);
/* Ends a job's whole process group and waits until it is gone. */
void c300x_livecam_end_job(struct c300x_command_job *job);

#endif
