#include "livecam_player.h"

#include <fcntl.h>
#include <signal.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/uio.h>
#include <unistd.h>

#ifndef F_SETPIPE_SZ
#define F_SETPIPE_SZ 1031
#define F_GETPIPE_SZ 1032
#endif

/* Room for two key frames of the largest size taken. */
#define PIPE_SIZE (1024 * 1024)
/* A pipe counts in pages: a unit is written only with two of them to spare. */
#define PIPE_SLACK 8192

/* The pipeline and its registry are the ones tried on the station (1.7.19):
 * hardware decoder, the video plane /dev/fb0 behind the GUI's plane, no clock.
 * A stand-in player replaces it in tests. */
static const char PLAY_SCRIPT[] =
    "[ -z \"$C300X_LIVECAM_PLAYER\" ] || exec \"$C300X_LIVECAM_PLAYER\" \"$2\" <\"$1\"\n"
    "export GST_REGISTRY=/.cache/gstreamer-1.0/registry.arm.bin GST_REGISTRY_UPDATE=no\n"
    "exec /usr/bin/gst-launch-1.0 -q fdsrc ! h264parse ! imxvpudec ! imxipuvideosink framebuffer=\"$2\""
    " window-x-coord=0 window-y-coord=0 window-width=800 window-height=480 force-aspect-ratio=false"
    " use-vsync=false sync=false <\"$1\"\n";

static const char *fifo_path(void)
{
    return c300x_livecam_path("C300X_LIVECAM_FIFO", "/var/tmp/c300x-livecam.h264");
}

void c300x_livecam_player_init(struct c300x_livecam_player *player)
{
    c300x_command_job_init(&player->job);
    player->fd = -1;
    player->pipe_size = 0;
    player->resync = 1;
    player->key_frames = 0;
    player->dropped = 0;
}

int c300x_livecam_player_available(void)
{
    return access(c300x_livecam_path("C300X_LIVECAM_PLAYER", "/usr/bin/gst-launch-1.0"), X_OK) == 0;
}

int c300x_livecam_player_running(const struct c300x_livecam_player *player)
{
    return player->job.pid > 0;
}

void c300x_livecam_end_job(struct c300x_command_job *job)
{
    if (job->pid > 0) {
        (void)kill(-job->pid, SIGKILL);
    }
    for (int round = 0; round < 100 && job->pid > 0; round++) {
        c300x_command_job_tick(job);
        if (job->pid > 0) {
            (void)usleep(2000);
        }
    }
    c300x_command_job_close(job);
    c300x_command_job_init(job);
}

void c300x_livecam_player_stop(struct c300x_livecam_player *player)
{
    c300x_livecam_end_job(&player->job);
    if (player->fd >= 0) {
        close(player->fd);
        (void)unlink(fifo_path());
    }
    player->fd = -1;
}

int c300x_livecam_player_start(struct c300x_livecam_player *player)
{
    const char *fifo = fifo_path();
    char *argv[] = {"/bin/sh", "-c", (char *)PLAY_SCRIPT, "c300x-livecam-player", (char *)fifo,
        (char *)c300x_livecam_path("C300X_LIVECAM_VIDEO_FB", "/dev/fb0"), NULL};

    if (player->job.pid > 0 || player->fd >= 0) {
        return 0;
    }
    c300x_livecam_player_init(player);
    /* The agent holds both ends: the player finds a writer when it opens the
     * pipe, and sees its end once the agent is gone. */
    (void)unlink(fifo);
    if (mkfifo(fifo, 0600) != 0
        || (player->fd = open(fifo, O_RDWR | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW)) < 0) {
        (void)unlink(fifo);
        return 0;
    }
    (void)fcntl(player->fd, F_SETPIPE_SZ, PIPE_SIZE);
    player->pipe_size = fcntl(player->fd, F_GETPIPE_SZ);
    if (player->pipe_size <= PIPE_SLACK || !c300x_command_job_start_wait(&player->job, argv[0], argv, 0)) {
        c300x_livecam_player_stop(player);
        return 0;
    }
    return 1;
}

void c300x_livecam_player_unit(void *context, const unsigned char *nal, size_t len)
{
    static const unsigned char start[4] = {0, 0, 0, 1};
    struct c300x_livecam_player *player = context;
    struct iovec parts[2] = {{(void *)start, sizeof(start)}, {(void *)nal, len}};
    int type = len > 0 ? nal[0] & 0x1f : 0, queued = 0;

    if (player->fd < 0 || len == 0) {
        return;
    }
    /* Pictures that build on one the player never got would only show errors. */
    if (player->resync && type >= 1 && type <= 4) {
        return;
    }
    /* A unit goes in whole or not at all: a player that falls behind loses
     * pictures up to the next key frame, the agent never waits for it. */
    if (ioctl(player->fd, FIONREAD, &queued) != 0
        || (size_t)queued + len + sizeof(start) + PIPE_SLACK > (size_t)player->pipe_size
        || writev(player->fd, parts, 2) != (ssize_t)(len + sizeof(start))) {
        player->resync = 1;
        player->dropped++;
        return;
    }
    if (type == 5) {
        player->resync = 0;
        player->key_frames++;
    }
}

int c300x_livecam_player_prepare(const struct c300x_livecam_player *player, struct pollfd *fd)
{
    return c300x_command_job_prepare(&player->job, fd);
}

void c300x_livecam_player_tick(struct c300x_livecam_player *player)
{
    c300x_command_job_tick(&player->job);
}
