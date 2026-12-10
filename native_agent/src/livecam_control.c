#include "livecam_url.h"

#include <stdio.h>
#include <string.h>

int c300x_livecam_control_peer(const struct c300x_livecam_rtsp *rtsp, const char *url)
{
    struct c300x_livecam_target target;
    if (!rtsp->tls) return !strncmp(url, "rtsp://", 7);
    return c300x_livecam_parse_url(url, &target) && target.secure && !target.user[0] &&
        target.port == rtsp->port && !strcmp(target.host, rtsp->host);
}

/* Collapse literal dot segments without decoding the path or touching the query. */
static void normalize_path(char *path)
{
    char *out = path, *in = path;
    while (*in == '/') {
        size_t n = strcspn(in + 1, "/?#");
        if (n == 1 && in[1] == '.') {
            in += 2;
        } else if (n == 2 && !strncmp(in + 1, "..", 2)) {
            while (out > path && out[-1] != '/') out--;
            if (out > path) out--;
            in += 3;
        } else {
            memmove(out, in, n + 1);
            out += n + 1;
            in += n + 1;
            continue;
        }
        if (*in != '/') *out++ = '/';
    }
    memmove(out, in, strlen(in) + 1);
}

int c300x_livecam_control_url(const struct c300x_livecam_rtsp *rtsp, char *control, size_t capacity)
{
    const char *base = rtsp->base;
    size_t base_len = strlen(base);
    char ref[sizeof(rtsp->control)];
    int n;
    if (strlen(control) >= sizeof(ref) || strpbrk(control, " \t\r\n") || !strncmp(control, "//", 2)) return 0;
    strcpy(ref, control);
    if (!strncmp(ref, "rtsp://", 7) || !strncmp(ref, "rtsps://", 8))
        return c300x_livecam_control_peer(rtsp, ref);
    if (!*ref || !strcmp(ref, "*")) return snprintf(control, capacity, "%s", base) < (int)capacity;
    if (ref[0] == '/') {
        const char *authority = strstr(base, "://") + 3;
        size_t host_end = (size_t)(authority - base) + strcspn(authority, "/?#");
        n = snprintf(control, capacity, "%.*s%s", (int)host_end, base, ref);
        if (n <= 0 || (size_t)n >= capacity) return 0;
        normalize_path(control + host_end);
        return 1;
    }
    /* Relative tracks follow the base as in FFmpeg and live555; Dahua-type cameras keep the stream selection in its query. */
    n = snprintf(control, capacity, "%s%s%s", base, base_len && base[base_len - 1] == '/' ? "" : "/", ref);
    return n > 0 && (size_t)n < capacity;
}
