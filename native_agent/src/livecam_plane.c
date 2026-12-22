#include "livecam_plane.h"
#include "livecam_player.h"

#include <errno.h>
#include <fcntl.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>

/* The i.MX framebuffer driver's call, as the station's global_alpha tool makes it. */
struct mxcfb_gbl_alpha {
    int enable;
    int alpha;
};
#define MXCFB_SET_GBL_ALPHA _IOW('F', 0x21, struct mxcfb_gbl_alpha)
_Static_assert(MXCFB_SET_GBL_ALPHA == 0x40084621UL, "the station's global alpha request");

struct local_alpha { unsigned enable, in_pixel, buffers[2]; };
#define SET_LOCAL_ALPHA _IOWR('F', 0x26, struct local_alpha)

/* Waits until no process holds the pipe's writing end any more, which is the
 * case once the agent has ended in whatever way, and then makes the GUI's
 * plane opaque with the station's own tool. The agent ends a guard it no
 * longer needs before it lets go of the pipe. */
static const char GUARD_SCRIPT[] =
    "read x <\"$1\"\n"
    "if [ \"$2\" = local ]; then exec \"$3\" 1 1; fi\n"
    "LD_LIBRARY_PATH=/home/bticino/lib exec \"${C300X_LIVECAM_ALPHA_TOOL:-/usr/local/bin/global_alpha}\" 1 1 255\n";

static const char *gui_fb(void)
{
    return c300x_livecam_path("C300X_LIVECAM_GUI_FB", "/dev/fb1");
}

static const char *marker(void)
{
    return c300x_livecam_path("C300X_LIVECAM_HIDDEN_FILE", "/var/tmp/c300x-livecam-gui-hidden");
}

static const char *guard_fifo(void)
{
    return c300x_livecam_path("C300X_LIVECAM_GUARD_FIFO", "/var/tmp/c300x-livecam.guard");
}

static int set_alpha(int alpha, int local)
{
    struct mxcfb_gbl_alpha value = {1, alpha};
    int fd = open(gui_fb(), O_RDWR | O_CLOEXEC);
    struct local_alpha pixel = {1, 1, {0, 0}};
    int ok = fd >= 0 && (local ? ioctl(fd, SET_LOCAL_ALPHA, &pixel)
                               : ioctl(fd, MXCFB_SET_GBL_ALPHA, &value)) == 0;

    if (fd >= 0) close(fd);
    return ok;
}

void c300x_livecam_plane_init(struct c300x_livecam_plane *plane)
{
    c300x_command_job_init(&plane->guard);
    plane->local_alpha = 0;
    plane->guard_fd = -1;
    plane->hidden = 0;
    plane->restoring = 0;
}

int c300x_livecam_plane_available(void)
{
    return access(gui_fb(), W_OK) == 0 && access(c300x_livecam_video_fb(), W_OK) == 0
        && access(c300x_livecam_path("C300X_LIVECAM_ALPHA_TOOL", "/usr/local/bin/global_alpha"), X_OK) == 0;
}

static const char *local_tool(void)
{
    return c300x_livecam_path("C300X_PANEL_LOCAL_ALPHA", "/usr/local/bin/local_alpha");
}

int c300x_livecam_local_available(void)
{
    return access(gui_fb(), R_OK | W_OK) == 0 && access(c300x_livecam_video_fb(), R_OK | W_OK) == 0
        && access(local_tool(), X_OK) == 0
        && access(c300x_livecam_path("C300X_PANEL_TSLIB", "/usr/lib/libts.so.0"), R_OK) == 0
        && access(c300x_livecam_path("C300X_PANEL_TOUCH", "/dev/input/touchscreen0"), R_OK) == 0
        && access(c300x_livecam_path("C300X_PANEL_CAL", "/home/bticino/cfg/extra/pointercal"), R_OK) == 0;
}

void c300x_livecam_local_recover(void)
{
    if (access(marker(), F_OK) == 0 && set_alpha(255, 1)) (void)unlink(marker());
}

void c300x_livecam_plane_recover(void)
{
    if (access(marker(), F_OK) == 0 && set_alpha(255, 0)) (void)unlink(marker());
}

int c300x_livecam_plane_armed(const struct c300x_livecam_plane *plane)
{
    return plane->guard.pid > 0;
}

void c300x_livecam_plane_disarm(struct c300x_livecam_plane *plane)
{
    if (plane->restoring) return;
    c300x_livecam_plane_show(plane);
    if (plane->hidden && plane->guard.pid > 0 && plane->guard_fd >= 0) {
        /* Wake the guard even if its shell has not opened the FIFO yet. */
        ssize_t n;
        do { n = write(plane->guard_fd, "\n", 1); } while (n < 0 && errno == EINTR);
        if (n == 1) plane->restoring = 1;
        return;
    }
    c300x_livecam_end_job(&plane->guard);
    if (plane->guard_fd >= 0) {
        close(plane->guard_fd);
        (void)unlink(guard_fifo());
    }
    plane->guard_fd = -1;
}

int c300x_livecam_plane_arm(struct c300x_livecam_plane *plane)
{
    const char *fifo = guard_fifo();
    char *argv[] = {"/bin/sh", "-c", (char *)GUARD_SCRIPT, "c300x-livecam-guard", (char *)fifo,
        plane->local_alpha ? "local" : "global", (char *)local_tool(), NULL};

    if (plane->hidden || plane->guard.pid > 0 || plane->guard_fd >= 0) {
        return 0;
    }
    (void)unlink(fifo);
    if (mkfifo(fifo, 0600) != 0
        || (plane->guard_fd = open(fifo, O_RDWR | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW)) < 0
        || !c300x_command_job_start_wait(&plane->guard, argv[0], argv, 0)) {
        c300x_livecam_plane_disarm(plane);
        (void)unlink(fifo);
        return 0;
    }
    return 1;
}

int c300x_livecam_plane_mark(struct c300x_livecam_plane *plane)
{
    int fd;

    if (plane->hidden) return 1;
    if (plane->guard.pid <= 0) {
        return 0;
    }
    /* The marker first: an agent that ends right after the change leaves it. */
    fd = open(marker(), O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0) {
        return 0;
    }
    close(fd);
    plane->hidden = 1;
    return 1;
}

int c300x_livecam_plane_hide(struct c300x_livecam_plane *plane)
{
    if (plane->hidden) return 1;
    if (!c300x_livecam_plane_mark(plane)) return 0;
    if (set_alpha(0, 0)) return 1;
    (void)unlink(marker());
    plane->hidden = 0;
    return 0;
}

void c300x_livecam_plane_show(struct c300x_livecam_plane *plane)
{
    /* A change that failed keeps the marker for the agent's next start. */
    if (plane->hidden && set_alpha(255, plane->local_alpha)) {
        (void)unlink(marker());
        plane->hidden = 0;
    }
}

int c300x_livecam_plane_prepare(const struct c300x_livecam_plane *plane, struct pollfd *fd)
{
    return c300x_command_job_prepare(&plane->guard, fd);
}

void c300x_livecam_plane_tick(struct c300x_livecam_plane *plane)
{
    c300x_command_job_tick(&plane->guard);
    if (plane->restoring && plane->guard.pid == 0) {
        if (plane->guard.exit_status == 0) {
            plane->hidden = 0;
            (void)unlink(marker());
        }
        plane->restoring = 0;
        c300x_livecam_plane_disarm(plane);
    }
}
