/* The local-alpha display uses tslib's filtered, calibrated screen coordinates.
 * Only load it on that display. Its descriptor belongs to this one session. */
#include <dlfcn.h>
#include <sys/time.h>

struct tsdev;
struct ts_sample {
    int x, y;
    unsigned pressure;
    struct timeval tv;
};

static struct tsdev *device;
static int (*read_sample)(struct tsdev *, struct ts_sample *, int);

static int coordinate(int pixel, int screen, int logical)
{
    if (pixel <= 0) return 0;
    if (pixel >= screen - 1) return logical - 1;
    return pixel * logical / screen;
}

static void read_touch(lv_indev_t *input, lv_indev_data_t *data)
{
    static lv_point_t last;
    static lv_indev_state_t state = LV_INDEV_STATE_RELEASED;
    struct ts_sample sample;
    (void)input;
    /* Bound work so a busy input device cannot delay a call. */
    for (int i = 0; i < 16; ++i) {
        if (read_sample(device, &sample, 1) != 1) break;
        lv_indev_state_t next = sample.pressure ? LV_INDEV_STATE_PRESSED : LV_INDEV_STATE_RELEASED;
        if (sample.pressure) {
            last.x = coordinate(sample.x, SCREEN_WIDTH, SOURCE_WIDTH);
            last.y = coordinate(sample.y, SCREEN_HEIGHT, SOURCE_HEIGHT);
        }
        if (next != state) {
            state = next;
            break;
        }
    }
    data->point = last;
    data->state = state;
}

static bool calibrated_touch(void)
{
    const char *cal = "/home/bticino/cfg/extra/pointercal";
    void *lib = dlopen("/usr/lib/libts.so.0", RTLD_NOW | RTLD_LOCAL);
    if (!lib || access(cal, R_OK) || setenv("TSLIB_CALIBFILE", cal, 1)) return false;
    struct tsdev *(*open_touch)(const char *, int) = dlsym(lib, "ts_open");
    int (*configure)(struct tsdev *) = dlsym(lib, "ts_config");
    int (*descriptor)(struct tsdev *) = dlsym(lib, "ts_fd");
    read_sample = dlsym(lib, "ts_read");
    if (!open_touch || !configure || !descriptor || !read_sample) return false;
    device = open_touch("/dev/input/touchscreen0", 1);
    if (!device || configure(device)) return false;
    int fd = descriptor(device);
    if (fd < 0 || grab(fd, 1)) return false;
    plane.touch = fd;
    lv_indev_t *touch = lv_indev_create();
    if (!touch) return false;
    lv_indev_set_type(touch, LV_INDEV_TYPE_POINTER);
    lv_indev_set_read_cb(touch, read_touch);
    return true;
}
