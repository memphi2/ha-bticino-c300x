#include "floor_bell.h"
#include "device_detect.h"
#include "firmware_version.h"

#include <errno.h>
#include <fcntl.h>
#include <linux/input.h>
#include <poll.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

#ifndef C300X_FLOOR_INPUT_DIR
#define C300X_FLOOR_INPUT_DIR "/dev/input"
#endif

static int key_bit(int fd, unsigned key, int state)
{
    unsigned char bits[KEY_MAX / 8 + 1] = {0};
    int size = ioctl(fd, state ? EVIOCGKEY(sizeof(bits)) : EVIOCGBIT(EV_KEY, sizeof(bits)), bits);
    if (size <= (int)(key / 8)) return -1;
    return (bits[key / 8] >> (key % 8)) & 1;
}

static int open_gpio(const char *path, unsigned key, int *down)
{
    int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    struct input_id id;
    char phys[64] = {0};
    if (fd < 0) return -1;
    if (ioctl(fd, EVIOCGID, &id) == 0 && id.bustype == BUS_HOST
        && ioctl(fd, EVIOCGPHYS(sizeof(phys)), phys) == (int)sizeof("gpio-keys/input0")
        && !memcmp(phys, "gpio-keys/input0", sizeof("gpio-keys/input0"))
        && key_bit(fd, key, 0) == 1 && (*down = key_bit(fd, key, 1)) >= 0) return fd;
    close(fd);
    return -1;
}

void c300x_floor_bell_close(struct c300x_floor_bell *bell)
{
    if (bell->fd >= 0) close(bell->fd);
    bell->fd = -1;
}

void c300x_floor_bell_open(struct c300x_floor_bell *bell)
{
    struct c300x_device_profile profile = c300x_device_profile();
    char version[C300X_MAX_VERSION_LEN];
    *bell = (struct c300x_floor_bell){.fd = -1};
    if (profile.model_check != C300X_MODEL_CHECK_OK) return;
    resolve_device_firmware(NULL, version, sizeof(version));
    /* Stock Zia DT: gpio-keys/ch_piano. BtClass uses event2 for external keys. */
    if (profile.model == C300X_DEVICE_MODEL_C300X && (!strcmp(version, "1.7.19")
        || !strcmp(version, "2.0.2") || !strcmp(version, "3.0.6"))) {
        bell->key = 6;
        bell->fd = open_gpio(C300X_FLOOR_INPUT_DIR "/event2", bell->key, &bell->down);
    } else if (profile.model == C300X_DEVICE_MODEL_C100X && !strcmp(version, "1.5.8")) {
        /* Shark DT: gpio-keys/floor_call. Qt's keymap spans event0 and event1. */
        bell->key = 213;
        bell->fd = open_gpio(C300X_FLOOR_INPUT_DIR "/event0", bell->key, &bell->down);
        int down, second = open_gpio(C300X_FLOOR_INPUT_DIR "/event1", bell->key, &down);
        if (second >= 0) {
            if (bell->fd >= 0) {
                close(second);
                c300x_floor_bell_close(bell);
            } else {
                bell->fd = second;
                bell->down = down;
            }
        }
    }
}

unsigned c300x_floor_bell_ready(struct c300x_floor_bell *bell, short revents)
{
    struct input_event events[16];
    unsigned presses = 0;
    if (bell->fd < 0) return 0;
    if (revents & (POLLHUP | POLLERR | POLLNVAL)) goto lost;
    if (!(revents & POLLIN)) return 0;
    ssize_t len = read(bell->fd, events, sizeof(events));
    if (len < 0 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)) return 0;
    if (len <= 0 || (size_t)len % sizeof(*events) != 0) goto lost;
    for (size_t i = 0; i < (size_t)len / sizeof(*events); i++) {
        const struct input_event *e = &events[i];
        if (e->type == EV_SYN && e->code == SYN_DROPPED) bell->dropped = 1;
        if (bell->dropped) {
            if (e->type == EV_SYN && e->code == SYN_REPORT) {
                bell->down = key_bit(bell->fd, bell->key, 1);
                if (bell->down < 0) goto lost;
                bell->dropped = 0;
            }
        } else if (e->type == EV_KEY && e->code == bell->key) {
            if (e->value == 1 && !bell->down) presses++;
            if (e->value == 0 || e->value == 1) bell->down = e->value;
        }
    }
    return presses;
lost:
    c300x_floor_bell_close(bell);
    return presses;
}
