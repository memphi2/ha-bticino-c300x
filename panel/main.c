/* The station executable: the live panel on the Classe 300X screen.
 *
 * The agent starts it with the HA session socket on fd 0 and fd 1. The panel
 * draws a 1024 x 600 layout, scales it to the 800 x 480 video plane and hides
 * the station's GUI plane above it while it runs. Every exit path shows that
 * plane again, blanks the video plane and releases the touch screen. */
#include "lvgl.h"
#include "live.h"
#include "scale.h"
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#define STATION_BUSY 16
static bool local_alpha;
#ifndef PANEL_HOST_CHECK
#define VIDEO_PLANE "/dev/fb0"
#define GUI_PLANE "/dev/fb1"
#define TOUCH "/dev/input/event1"
#define LCDSINK "/var/tmp/lcdsink"
/* MXCFB_SET_GBL_ALPHA as the public i.MX framebuffer header defines it. */
struct global_alpha {
    int enable, alpha;
};
#define SET_GLOBAL_ALPHA _IOW('F', 0x21, struct global_alpha)
_Static_assert(SET_GLOBAL_ALPHA == 0x40084621u, "global alpha ioctl number");

static int set_alpha(int fd, int alpha)
{
    if (local_alpha && alpha == 255) {
        struct local_alpha { unsigned enable, in_pixel, buffers[2]; } pixel = {1, 1, {0, 0}};
        return ioctl(fd, _IOWR('F', 0x26, struct local_alpha), &pixel);
    }
    struct global_alpha value = {1, alpha};
    return ioctl(fd, SET_GLOBAL_ALPHA, &value);
}

static int grab(int fd, int on)
{
    return ioctl(fd, EVIOCGRAB, on);
}

/* The byte offset of the visible area and the line length of the plane. */
static bool geometry(int fd, size_t *offset, size_t *stride)
{
    struct fb_var_screeninfo var;
    struct fb_fix_screeninfo fix;
    if (ioctl(fd, FBIOGET_VSCREENINFO, &var) || ioctl(fd, FBIOGET_FSCREENINFO, &fix) ||
        var.bits_per_pixel != 32 || var.xres != SCREEN_WIDTH || var.yres != SCREEN_HEIGHT ||
        fix.line_length < SCREEN_WIDTH * 4 || fix.line_length % 4 || var.xoffset ||
        var.yoffset >= 4096)
        return false;
    *stride = fix.line_length;
    *offset = (size_t)var.yoffset * fix.line_length;
    return *offset + (size_t)SCREEN_HEIGHT * fix.line_length <= fix.smem_len;
}
#else
/* The host check: plain files in the working directory stand in for the
 * devices, and the GUI plane file records the last alpha as text. */
#define VIDEO_PLANE "fb0"
#define GUI_PLANE "fb1"
#define TOUCH "event1"
#define LCDSINK "lcdsink"

static int set_alpha(int fd, int alpha)
{
    char text[4];
    int n = alpha ? 3 : 1;
    memcpy(text, alpha ? "255" : "0", (size_t)n);
    return ftruncate(fd, 0) || pwrite(fd, text, (size_t)n, 0) != n ? -1 : 0;
}

static int grab(int fd, int on)
{
    (void)fd;
    (void)on;
    return 0;
}

static bool geometry(int fd, size_t *offset, size_t *stride)
{
    (void)fd;
    *offset = 0;
    *stride = SCREEN_WIDTH * 4;
    return true;
}
#endif

/* Only what a signal handler may touch: descriptors and the mapping. */
static struct {
    int gui, touch;
    uint32_t *pixels;
    size_t stride, size, offset;
    volatile sig_atomic_t hidden;
} plane = {-1, -1, NULL, 0, 0, 0, 0};
static uint32_t *frame;

static bool station_busy(void);

/* Async-signal-safe: system calls and plain stores only. The video plane is
 * left alone while the station shows its own video (LCDSINK reads 1). */
static void restore(void)
{
    if (plane.gui >= 0 && plane.hidden) {
        set_alpha(plane.gui, 255);
        plane.hidden = 0;
    }
    if (plane.pixels && !station_busy()) {
        for (int y = 0; y < SCREEN_HEIGHT; y++) {
            uint32_t *row = (uint32_t *)((char *)plane.pixels + plane.offset + y * plane.stride);
            for (int x = 0; x < SCREEN_WIDTH; x++)
                row[x] = 0;
        }
    }
    if (plane.touch >= 0)
        grab(plane.touch, 0);
}

static void stop(int sig)
{
    restore();
    _exit(128 + sig);
}

/* Writes to a closed session fail with EPIPE and end the session normally. */
static void ignore(int sig)
{
    (void)sig;
}

static void handle_signals(void)
{
    static const int fatal[] = {SIGTERM, SIGINT, SIGHUP, SIGALRM, SIGQUIT,
                                SIGSEGV, SIGBUS,  SIGFPE, SIGILL,  SIGABRT};
    struct sigaction action;
    memset(&action, 0, sizeof action);
    sigfillset(&action.sa_mask);
    action.sa_handler = stop;
    for (size_t i = 0; i < sizeof fatal / sizeof *fatal; i++)
        sigaction(fatal[i], &action, NULL);
    action.sa_handler = ignore;
    sigaction(SIGPIPE, &action, NULL);
}

/* The station shows its own video, e.g. a door call, while LCDSINK reads 1. */
static bool station_busy(void)
{
    int fd = open(LCDSINK, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0)
        return false;
    char state = 0;
    ssize_t n = read(fd, &state, 1);
    close(fd);
    return n == 1 && state == '1';
}

static bool open_video_plane(void)
{
    int fd = open(VIDEO_PLANE, O_RDWR | O_CLOEXEC);
    if (fd < 0)
        return false;
    if (geometry(fd, &plane.offset, &plane.stride)) {
        plane.size = plane.offset + (size_t)SCREEN_HEIGHT * plane.stride;
        void *map = mmap(NULL, plane.size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
        if (map != MAP_FAILED)
            plane.pixels = map;
    }
    close(fd);
    return plane.pixels != NULL;
}

#ifndef PANEL_HOST_CHECK
#include "calibrated_touch.h"
#endif

static bool grab_touch(void)
{
#ifdef PANEL_HOST_CHECK
    return true;
#else
    if (local_alpha) return calibrated_touch();
#endif
    int fd = open(TOUCH, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0)
        return false;
    if (grab(fd, 1)) {
        close(fd);
        return false;
    }
    plane.touch = fd;
    /* lv_evdev closes the descriptor itself when creation fails. */
    lv_indev_t *touch = lv_evdev_create_fd(LV_INDEV_TYPE_POINTER, fd);
    if (!touch) {
        plane.touch = -1;
        return false;
    }
    /* Calibration of the resistive panel, mapped to the layout size. */
    lv_evdev_set_calibration(touch, 132, 3826, 4086, 108);
    return true;
}

static bool hide_gui(void)
{
    plane.gui = open(GUI_PLANE, O_RDWR | O_CLOEXEC);
    if (plane.gui < 0)
        return false;
    plane.hidden = 1;
    if (set_alpha(plane.gui, 0)) {
        plane.hidden = 0;
        return false;
    }
    return true;
}

/* LVGL's direct render mode keeps the whole frame current, so the
 * neighbours of an area are valid. */
static void flush(lv_display_t *d, const lv_area_t *area, uint8_t *pixels)
{
    (void)pixels;
    scale_area(frame, (uint32_t *)((char *)plane.pixels + plane.offset),
               (int)(plane.stride / 4), area->x1, area->y1, area->x2, area->y2);
    lv_display_flush_ready(d);
}

/* LVGL's clock for animations, timers, the heartbeat and the idle limit. */
static uint32_t milliseconds(void)
{
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (uint32_t)now.tv_sec * 1000u + (uint32_t)(now.tv_nsec / 1000000);
}

static int finish(int result)
{
    /* On idle only the agent's guarded handover should reveal the GUI. */
    if (result == 5) plane.hidden = 0;
    restore();
    return result;
}

enum { CONTROL = 3 };
static bool offline;
static uint32_t last_keep;

static bool socket_type(int fd, int expected)
{
    int type;
    socklen_t len = sizeof type;
    return !getsockopt(fd, SOL_SOCKET, SO_TYPE, &type, &len) && type == expected;
}

static bool disconnect_session(void)
{
    /* Close both references; a delayed UI callback cannot write to the next session. */
    int empty = open("/dev/null", O_RDWR | O_CLOEXEC);
    if (empty < 0 || dup2(empty, 0) < 0 || dup2(empty, 1) < 0) return false;
    close(empty);
    fflush(stdout);
    clearerr(stdout);
    live_disconnect();
    offline = true;
    last_keep = lv_tick_get();
    return send(CONTROL, "D", 1, MSG_DONTWAIT | MSG_NOSIGNAL) == 1;
}

/* Exactly one record per frame. Malformed control records terminate the
 * process, closing any descriptors they brought with them. */
static bool check_control(void)
{
    if (offline && lv_tick_elaps(last_keep) > 4000) return false;
    char command;
    struct iovec data = {&command, 1};
    union {
        struct cmsghdr align;
        unsigned char bytes[CMSG_SPACE(sizeof(int))];
    } rights;
    struct msghdr msg = {.msg_iov = &data, .msg_iovlen = 1,
                          .msg_control = rights.bytes, .msg_controllen = sizeof rights.bytes};
    ssize_t n = recvmsg(CONTROL, &msg, MSG_DONTWAIT | MSG_CMSG_CLOEXEC);
    if (n < 0) return errno == EAGAIN || errno == EINTR;
    if (n != 1 || (msg.msg_flags & (MSG_TRUNC | MSG_CTRUNC))) return false;
    struct cmsghdr *c = CMSG_FIRSTHDR(&msg);
    if (command == 'K' && !c) {
        last_keep = lv_tick_get();
        return true;
    }
    if (!offline || command != 'R' || !c || c->cmsg_level != SOL_SOCKET ||
        c->cmsg_type != SCM_RIGHTS || c->cmsg_len != CMSG_LEN(sizeof(int))) return false;
    int fd;
    memcpy(&fd, CMSG_DATA(c), sizeof fd);
    if (!socket_type(fd, SOCK_STREAM) || fcntl(fd, F_SETFL, O_NONBLOCK) < 0 ||
        dup2(fd, 0) < 0 || dup2(fd, 1) < 0) return false;
    close(fd);
    clearerr(stdout);
    offline = false;
    live_reconnect();
    return true;
}

int main(int argc, char **argv)
{
    local_alpha = argc == 2 && !strcmp(argv[1], "--live-local");
    if (argc != 2 || (!local_alpha && strcmp(argv[1], "--live")))
        return 2;
    handle_signals();
    bool managed = socket_type(CONTROL, SOCK_SEQPACKET);
    if (managed && fcntl(CONTROL, F_SETFD, FD_CLOEXEC) < 0) return 8;
    if (station_busy())
        return STATION_BUSY;
    /* The session must deliver its first complete snapshot in time. */
    alarm(12);
    lv_init();
    lv_tick_set_cb(milliseconds);
    if (!open_video_plane())
        return finish(9);
    size_t bytes = (size_t)SOURCE_WIDTH * SOURCE_HEIGHT * 4;
    frame = calloc(1, bytes);
    lv_display_t *d = frame ? lv_display_create(SOURCE_WIDTH, SOURCE_HEIGHT) : NULL;
    if (!d)
        return finish(1);
    lv_display_set_color_format(d, LV_COLOR_FORMAT_XRGB8888);
    lv_display_set_buffers(d, frame, NULL, bytes, LV_DISPLAY_RENDER_MODE_DIRECT);
    lv_display_set_flush_cb(d, flush);
    if (!grab_touch())
        return finish(9);
    if (!live_start(local_alpha))
        return finish(1);
    bool announced = false, presented = false;
    uint32_t checked = lv_tick_get();
    for (;;) {
        if (managed && !check_control()) return finish(8);
        if (!live_step()) {
            if (!managed || !presented || (live_result() != 7 && live_result() != 8)) break;
            if (!disconnect_session()) return finish(8);
            announced = false;
        }
        if (lv_tick_elaps(checked) >= 100) {
            checked = lv_tick_get();
            if (station_busy())
                return finish(STATION_BUSY);
        }
        /* Leave the station's GUI visible until the initial layout is ready. */
        if (!presented && !live_loaded()) {
            live_wait(30);
            continue;
        }
        uint32_t delay = lv_timer_handler();
        if (live_loaded() && !announced) {
            lv_obj_invalidate(lv_screen_active());
            lv_refr_now(d);
            if (!presented && !hide_gui())
                return finish(9);
            presented = true;
            if (puts("READY") < 0 || fflush(stdout)) {
                if (!managed || !disconnect_session()) return finish(8);
            } else announced = true;
        }
        delay = delay < 4 ? 4 : delay > 30 ? 30 : delay;
        live_wait(delay);
    }
    return finish(live_result());
}
