#include "brightness.h"
#include "device_profile.h"
#include "http_util.h"
#include "json_util.h"

#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#ifndef C300X_PANEL_ROOT
#define C300X_PANEL_ROOT "/sys/class/backlight"
#endif
#ifndef C300X_DEVICE_CPUINFO
#define C300X_DEVICE_CPUINFO "/proc/cpuinfo"
#endif

/* The board revision is the low four hexadecimal digits of Revision. */
static int board_revision(void)
{
    FILE *file = fopen(C300X_DEVICE_CPUINFO, "r");
    if (!file) return -1;
    char line[256];
    int revision = -1;
    while (fgets(line, sizeof(line), file)) {
        if (strncmp(line, "Revision", 8)) continue;
        const char *p = line + 8;
        p += strspn(p, " \t");
        if (*p++ != ':' || revision >= 0) { revision = -1; break; }
        p += strspn(p, " \t");
        size_t n = strspn(p, "0123456789abcdefABCDEF");
        if (n < 4 || n > 8 || strcmp(p + n, "\n")) break;
        revision = 0;
        for (size_t i = n - 4; i < n; i++) {
            int digit = p[i] <= '9' ? p[i] - '0' : (p[i] | 32) - 'a' + 10;
            revision = revision * 16 + digit;
        }
    }
    if (ferror(file)) revision = -1;
    fclose(file);
    return revision;
}

static int panel_open(unsigned features)
{
    if (!c300x_device_identity_allows_writes() || !c300x_device_display_features()) return -1;
    int revision = 0;
    if (features & C300X_STATION_PANEL_BY_REVISION) revision = board_revision();
    else if (!(features & C300X_STATION_PANEL_64)) return -1;
    if (revision < 0) return -1;
    /* These exact sysfs class links select the LCD, never an LED or fallback. */
    return open(revision <= 3 ? C300X_PANEL_ROOT "/i2c_kb_touch-bl" : C300X_PANEL_ROOT "/backlight",
                O_RDONLY | O_DIRECTORY | O_CLOEXEC);
}

static int attribute(int panel, const char *name)
{
    char buf[16];
    int fd = openat(panel, name, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return -1;
    ssize_t n = read(fd, buf, sizeof(buf));
    close(fd);
    if (n <= 0 || n == sizeof(buf)) return -1;
    if (buf[n - 1] == '\n') n--;
    if (!n) return -1;
    int value = 0;
    for (ssize_t i = 0; i < n; i++) {
        int digit = buf[i] - '0';
        if (digit < 0 || digit > 9 || value > (INT_MAX - digit) / 10) return -1;
        value = value * 10 + digit;
    }
    return value;
}

static int active_level(int panel, int maximum, const struct c300x_display_alerts *gui)
{
    struct pollfd listener = {.fd = gui->gui_fd, .events = POLLIN | POLLRDHUP};
    if (listener.fd < 0 || gui->screen_state != 1 || poll(&listener, 1, 0) != 0) return 0;
    int level = attribute(panel, "brightness");
    if (level < 1 || level > maximum || attribute(panel, "actual_brightness") != level
        || attribute(panel, "bl_power") != 0) return 0;
    return level;
}

static int set_level(int panel, int value, int maximum, const struct c300x_display_alerts *gui)
{
    char buf[16];
    int length = snprintf(buf, sizeof(buf), "%d\n", value);
    int target = openat(panel, "brightness", O_WRONLY | O_NOFOLLOW | O_CLOEXEC);
    if (target < 0) return 0;
    /* Recheck immediately before the single write. Never change power or retry. */
    int old = active_level(panel, maximum, gui);
    int ok = old && (old == value || write(target, buf, (size_t)length) == length);
    close(target);
    return ok && active_level(panel, maximum, gui) == value;
}

void c300x_brightness_api(int fd, const struct request *request, const char *firmware,
                          const struct c300x_display_alerts *gui)
{
    int post = !strcmp(request->method, "POST");
    int value = 0;
    if (!post && strcmp(request->method, "GET")) {
        c300x_http_send_json(fd, 405, "Method Not Allowed", "{\"ok\":false}\n");
        return;
    }
    if (post && (!c300x_json_int_field(request->body, "brightness", &value) || value < 1)) {
        c300x_http_send_json(fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_brightness\"}\n");
        return;
    }
    unsigned features = c300x_device_firmware_features(firmware);
    int panel = panel_open(features);
    int maximum = panel < 0 ? -1 : attribute(panel, "max_brightness");
    if ((features & C300X_STATION_PANEL_64) && maximum > 64) maximum = 64;
    int level = maximum > 1 ? active_level(panel, maximum, gui) : 0;
    if (post && level && value <= maximum)
        level = set_level(panel, value, maximum, gui) ? value : 0;
    if (panel >= 0) close(panel);
    if (maximum < 2) {
        c300x_http_send_json(fd, 404, "Not Found", "{\"ok\":false,\"error\":\"brightness_unsupported\"}\n");
    } else if (value > maximum) {
        c300x_http_send_json(fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_brightness\"}\n");
    } else if (post && !level) {
        c300x_http_send_json(fd, 409, "Conflict", "{\"ok\":false,\"error\":\"brightness_unavailable\"}\n");
    } else {
        char body[128];
        if (level)
            snprintf(body, sizeof(body), "{\"ok\":true,\"maximum\":%d,\"brightness\":%d}\n", maximum, level);
        else
            snprintf(body, sizeof(body), "{\"ok\":true,\"maximum\":%d,\"brightness\":null}\n", maximum);
        c300x_http_send_json(fd, 200, "OK", body);
    }
}
