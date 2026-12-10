#include "livecam_rtsp.h"

#include <stdlib.h>
#include <string.h>
#include <strings.h>

static const char *next_line(const char *line)
{
    const char *end = strchr(line, '\n');
    return end ? end + 1 : line + strlen(line);
}

int c300x_livecam_describe(struct c300x_livecam_rtsp *rtsp, const char *sdp)
{
    const char *section = NULL;
    int payload = -1;
    int media = 0;
    rtsp->session_control[0] = rtsp->control[0] = rtsp->sets[0] = '\0';
    for (const char *line = sdp; *line; line = next_line(line)) {
        if (!strncmp(line, "m=", 2)) {
            media = 1;
            if (payload >= 0) break;
            section = !strncmp(line, "m=video ", 8) ? next_line(line) : NULL;
        } else if (!media && !strncmp(line, "a=control:", 10)) {
            size_t len = strcspn(line + 10, "\r\n");
            if (!len || len >= sizeof(rtsp->session_control)) return -1;
            memcpy(rtsp->session_control, line + 10, len);
            rtsp->session_control[len] = '\0';
        } else if (section && !strncmp(line, "a=rtpmap:", 9)) {
            char *end;
            long type = strtol(line + 9, &end, 10);
            if (end != line + 9 && *end == ' ' && !strncasecmp(end + 1, "H264/90000", 10)
                && type >= 0 && type <= 127) payload = (int)type;
        }
    }
    if (payload < 0) return -1;
    /* fmtp may precede rtpmap. Read only the chosen payload's parameters. */
    for (const char *line = section; *line && strncmp(line, "m=", 2); line = next_line(line)) {
        size_t len = strcspn(line, "\r\n");
        if (!strncmp(line, "a=control:", 10) && len - 10 < sizeof(rtsp->control)) {
            memcpy(rtsp->control, line + 10, len - 10);
            rtsp->control[len - 10] = '\0';
        } else if (!strncmp(line, "a=fmtp:", 7)) {
            char *end;
            long type = strtol(line + 7, &end, 10);
            if (type != payload || end == line + 7 || *end != ' ') continue;
            const char *sets = strstr(end, "sprop-parameter-sets=");
            if (!sets || sets + 21 > line + len) continue;
            sets += 21;
            size_t n = strspn(sets, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=,");
            if (n && n < sizeof(rtsp->sets)) {
                memcpy(rtsp->sets, sets, n);
                rtsp->sets[n] = '\0';
            }
        }
    }
    return payload;
}
