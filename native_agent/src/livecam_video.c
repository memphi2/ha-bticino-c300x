#include "livecam_plane.h"
#include "livecam_player.h"

#include <fcntl.h>
#include <unistd.h>

#define SCREEN_BYTES (800 * 480 * 4)

const char *c300x_livecam_video_fb(void)
{
    return c300x_livecam_path("C300X_LIVECAM_VIDEO_FB", "/dev/fb0");
}

void c300x_livecam_video_blank(void)
{
    static unsigned char zeros[32 * 1024];
    int fd = open(c300x_livecam_video_fb(), O_WRONLY | O_CLOEXEC);

    for (off_t at = 0; fd >= 0 && at < SCREEN_BYTES; at += (off_t)sizeof(zeros)) {
        size_t size = SCREEN_BYTES - at < (off_t)sizeof(zeros) ? (size_t)(SCREEN_BYTES - at) : sizeof(zeros);
        if (pwrite(fd, zeros, size, at) != (ssize_t)size) {
            break;
        }
    }
    if (fd >= 0) close(fd);
}

int c300x_livecam_video_seen(void)
{
    unsigned char row[3200];
    int fd = open(c300x_livecam_video_fb(), O_RDONLY | O_CLOEXEC);
    /* The screen's middle line. */
    ssize_t size = fd >= 0 ? pread(fd, row, sizeof(row), SCREEN_BYTES / 2) : 0;
    int seen = 0;

    for (ssize_t i = 0; i < size && !seen; i++) {
        seen = row[i] != 0;
    }
    if (fd >= 0) close(fd);
    return seen;
}

int c300x_livecam_video_busy(void)
{
    char state = '0';
    /* The station's media program writes 1 here while it uses the video plane. */
    int fd = open(c300x_livecam_path("C300X_LIVECAM_LCDSINK", "/var/tmp/lcdsink"), O_RDONLY | O_CLOEXEC);

    if (fd >= 0) {
        (void)!read(fd, &state, 1);
        close(fd);
    }
    return state == '1';
}
