#include "livecam_rtsp.h"
#include "media_base64.h"
#include "time_util.h"

#include <arpa/inet.h>
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/socket.h>
#include <unistd.h>

enum { IDLE, CONNECTING, DESCRIBING, SETTING_UP, STARTING, STREAMING };

/* A whole RTP packet of the connection, and a reply with its description. */
#define IN_SIZE (4 + 65535 + 1)
#define TEXT_MAX 8192
#define STEP_MS 4000
/* A camera that sends nothing for this long has stopped. */
#define STALL_MS 6000
#define KEEPALIVE_MS 20000

struct target {
    char host[16];
    char path[C300X_LIVECAM_URL_LEN];
    char user[96];
    int port;
};

/* %41 to A; a wrong escape stays as it is. */
static void unescape(char *text)
{
    char *out = text;

    for (; *text != '\0'; text++) {
        if (text[0] == '%' && isxdigit((unsigned char)text[1]) && isxdigit((unsigned char)text[2])) {
            char digits[3] = {text[1], text[2], '\0'};
            *out++ = (char)strtol(digits, NULL, 16);
            text += 2;
        } else {
            *out++ = *text;
        }
    }
    *out = '\0';
}

static int parse_url(const char *url, struct target *target)
{
    const char *rest = url + 7, *slash, *at, *colon;
    struct in_addr address;
    size_t len = strlen(url);
    char authority[128];

    if (strncmp(url, "rtsp://", 7) != 0 || len >= C300X_LIVECAM_URL_LEN) {
        return 0;
    }
    for (size_t i = 0; i < len; i++) {
        /* Nothing that would end a request line or a header. */
        if (url[i] <= ' ' || url[i] > '~' || url[i] == '"' || url[i] == '\\') {
            return 0;
        }
    }
    slash = strchr(rest, '/');
    if (slash == NULL || slash == rest || (size_t)(slash - rest) >= sizeof(authority)) {
        return 0;
    }
    memcpy(authority, rest, (size_t)(slash - rest));
    authority[slash - rest] = '\0';
    at = strrchr(authority, '@');
    target->user[0] = '\0';
    if (at != NULL) {
        if ((size_t)(at - authority) >= sizeof(target->user) || memchr(authority, ':', (size_t)(at - authority)) == NULL) {
            return 0;
        }
        memcpy(target->user, authority, (size_t)(at - authority));
        target->user[at - authority] = '\0';
        unescape(target->user);
    }
    at = at != NULL ? at + 1 : authority;
    colon = strchr(at, ':');
    target->port = 554;
    if (colon != NULL) {
        char *end;
        long port = strtol(colon + 1, &end, 10);
        if (end == colon + 1 || *end != '\0' || port < 1 || port > 65535) {
            return 0;
        }
        target->port = (int)port;
    }
    len = colon != NULL ? (size_t)(colon - at) : strlen(at);
    if (len == 0 || len >= sizeof(target->host)) {
        return 0;
    }
    memcpy(target->host, at, len);
    target->host[len] = '\0';
    snprintf(target->path, sizeof(target->path), "%s", slash);
    return inet_pton(AF_INET, target->host, &address) == 1;
}

int c300x_livecam_url_valid(const char *url)
{
    struct target target;
    return parse_url(url, &target);
}

void c300x_livecam_rtsp_init(struct c300x_livecam_rtsp *rtsp)
{
    memset(rtsp, 0, sizeof(*rtsp));
    rtsp->fd = -1;
    rtsp->error = "";
}

int c300x_livecam_rtsp_active(const struct c300x_livecam_rtsp *rtsp)
{
    return rtsp->state != IDLE;
}

void c300x_livecam_rtsp_close(struct c300x_livecam_rtsp *rtsp)
{
    const char *error = rtsp->error;
    unsigned long dropped = rtsp->dropped + rtsp->rtp.dropped;

    if (rtsp->fd >= 0) {
        if (rtsp->session[0] != '\0') {
            char request[sizeof(rtsp->base) + 512];
            int len = snprintf(request, sizeof(request), "TEARDOWN %s RTSP/1.0\r\nCSeq: %d\r\nSession: %s\r\n%s\r\n",
                rtsp->base, ++rtsp->cseq, rtsp->session, rtsp->auth);
            (void)send(rtsp->fd, request, (size_t)len, MSG_NOSIGNAL | MSG_DONTWAIT);
        }
        close(rtsp->fd);
    }
    free(rtsp->in);
    c300x_livecam_rtp_free(&rtsp->rtp);
    c300x_livecam_rtsp_init(rtsp);
    rtsp->error = error;
    rtsp->dropped = dropped;
}

static void fail(struct c300x_livecam_rtsp *rtsp, const char *error)
{
    rtsp->error = error;
    c300x_livecam_rtsp_close(rtsp);
}

/* A request is far smaller than the connection's empty send buffer. */
static void request(struct c300x_livecam_rtsp *rtsp, int state, const char *method, const char *url,
    const char *more)
{
    char text[sizeof(rtsp->control) + 512];
    int len = snprintf(text, sizeof(text), "%s %s RTSP/1.0\r\nCSeq: %d\r\nUser-Agent: c300x-agent\r\n%s%s%s%s%s\r\n",
        method, url, ++rtsp->cseq, rtsp->auth, rtsp->session[0] != '\0' ? "Session: " : "", rtsp->session,
        rtsp->session[0] != '\0' ? "\r\n" : "", more);

    if (len <= 0 || (size_t)len >= sizeof(text)
        || send(rtsp->fd, text, (size_t)len, MSG_NOSIGNAL | MSG_DONTWAIT) != len) {
        fail(rtsp, "send_failed");
        return;
    }
    if (state != STREAMING) {
        rtsp->deadline_ms = c300x_monotonic_ms() + STEP_MS;
    }
    rtsp->state = state;
}

int c300x_livecam_rtsp_open(struct c300x_livecam_rtsp *rtsp, const char *url,
    c300x_livecam_nal_fn sink, void *context)
{
    struct target target;
    struct sockaddr_in address = {.sin_family = AF_INET};

    c300x_livecam_rtsp_close(rtsp);
    rtsp->dropped = 0;
    rtsp->error = "invalid_url";
    if (!parse_url(url, &target)) {
        return 0;
    }
    if (target.user[0] != '\0') {
        char encoded[140];
        if (!c300x_media_base64_encode((const unsigned char *)target.user, strlen(target.user), encoded, sizeof(encoded))) {
            return 0;
        }
        snprintf(rtsp->auth, sizeof(rtsp->auth), "Authorization: Basic %s\r\n", encoded);
    }
    snprintf(rtsp->url, sizeof(rtsp->url), "rtsp://%s:%d%s", target.host, target.port, target.path);
    snprintf(rtsp->base, sizeof(rtsp->base), "%s", rtsp->url);
    rtsp->error = "out_of_memory";
    rtsp->in = malloc(IN_SIZE);
    rtsp->fd = rtsp->in != NULL ? socket(AF_INET, SOCK_STREAM, 0) : -1;
    if (rtsp->fd < 0) {
        fail(rtsp, rtsp->in != NULL ? "unreachable" : "out_of_memory");
        return 0;
    }
    (void)fcntl(rtsp->fd, F_SETFD, FD_CLOEXEC);
    (void)fcntl(rtsp->fd, F_SETFL, O_NONBLOCK);
    address.sin_port = htons((unsigned short)target.port);
    (void)inet_pton(AF_INET, target.host, &address.sin_addr);
    if (connect(rtsp->fd, (struct sockaddr *)&address, sizeof(address)) != 0 && errno != EINPROGRESS) {
        fail(rtsp, "unreachable");
        return 0;
    }
    rtsp->error = "";
    rtsp->sink = sink;
    rtsp->context = context;
    rtsp->state = CONNECTING;
    rtsp->deadline_ms = c300x_monotonic_ms() + STEP_MS;
    return 1;
}

int c300x_livecam_rtsp_prepare(const struct c300x_livecam_rtsp *rtsp, struct pollfd *fd)
{
    long long left;

    *fd = (struct pollfd){.fd = rtsp->fd, .events = rtsp->state == CONNECTING ? POLLOUT : POLLIN};
    if (rtsp->state == IDLE) {
        return -1;
    }
    left = rtsp->deadline_ms - c300x_monotonic_ms();
    return left <= 0 ? 0 : left < 1000 ? (int)left : 1000;
}

/* The value of a header of the reply, without the blanks before it; empty
 * when it is longer than out_len. */
static int header(const char *reply, const char *name, char *out, size_t out_len)
{
    size_t name_len = strlen(name);

    for (const char *line = strstr(reply, "\r\n"); line != NULL; line = strstr(line + 2, "\r\n")) {
        if (strncasecmp(line + 2, name, name_len) == 0 && line[2 + name_len] == ':') {
            const char *value = line + 3 + name_len;
            size_t len;
            value += strspn(value, " \t");
            len = strcspn(value, "\r\n");
            if (len >= out_len) {
                len = 0;
            }
            memcpy(out, value, len);
            out[len] = '\0';
            return 1;
        }
    }
    return 0;
}

/* The H.264 video of the description: its payload type, or -1. */
static int describe(struct c300x_livecam_rtsp *rtsp, const char *sdp)
{
    int video = 0, payload_type = -1;

    rtsp->control[0] = '\0';
    rtsp->sets[0] = '\0';
    for (const char *line = sdp; *line != '\0'; line += strcspn(line, "\n"), line += *line == '\n') {
        size_t len = strcspn(line, "\r\n");

        if (strncmp(line, "m=", 2) == 0) {
            /* The first video only. */
            video = payload_type < 0 && strncmp(line, "m=video ", 8) == 0;
        } else if (!video) {
            continue;
        } else if (strncmp(line, "a=rtpmap:", 9) == 0) {
            char *name;
            long type = strtol(line + 9, &name, 10);
            if (name != line + 9 && *name == ' ' && strncasecmp(name + 1, "H264/90000", 10) == 0
                && type >= 0 && type <= 127) {
                payload_type = (int)type;
            }
        } else if (strncmp(line, "a=control:", 10) == 0 && len - 10 < sizeof(rtsp->control)) {
            memcpy(rtsp->control, line + 10, len - 10);
            rtsp->control[len - 10] = '\0';
        } else if (strncmp(line, "a=fmtp:", 7) == 0) {
            const char *sets = strstr(line, "sprop-parameter-sets=");
            size_t sets_len = sets != NULL && sets < line + len ? strspn(sets + 21,
                "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/=,") : 0;
            if (sets_len > 0 && sets_len < sizeof(rtsp->sets)) {
                memcpy(rtsp->sets, sets + 21, sets_len);
                rtsp->sets[sets_len] = '\0';
            }
        }
    }
    return payload_type;
}

/* What SETUP names: the video's own address, whole or below the stream's. */
static int control_url(struct c300x_livecam_rtsp *rtsp)
{
    char control[sizeof(rtsp->control)];
    size_t base_len = strlen(rtsp->base);
    int len;

    snprintf(control, sizeof(control), "%s", rtsp->control);
    if (strchr(control, ' ') != NULL) {
        return 0;
    }
    if (strncmp(control, "rtsp://", 7) == 0) {
        return 1;
    }
    len = control[0] == '\0' || strcmp(control, "*") == 0
        ? snprintf(rtsp->control, sizeof(rtsp->control), "%s", rtsp->base)
        : snprintf(rtsp->control, sizeof(rtsp->control), "%s%s%s", rtsp->base,
            base_len > 0 && rtsp->base[base_len - 1] == '/' ? "" : "/", control);
    return len > 0 && (size_t)len < sizeof(rtsp->control);
}

static void reply(struct c300x_livecam_rtsp *rtsp, const char *text, const char *body)
{
    char value[sizeof(rtsp->base)];
    int status = 0, payload_type;

    if (sscanf(text, "RTSP/1.%*d %d", &status) != 1) {
        /* A request of the server while the video runs is left unanswered. */
        if (rtsp->state != STREAMING) {
            fail(rtsp, "invalid_response");
        }
        return;
    }
    if (rtsp->state == STREAMING) {
        return;
    }
    if (status != 200) {
        fail(rtsp, status == 401 ? "auth_failed" : status == 404 ? "not_found" : "refused");
        return;
    }
    switch (rtsp->state) {
    case DESCRIBING:
        if (header(text, "Content-Base", value, sizeof(value)) && strncmp(value, "rtsp://", 7) == 0
            && strchr(value, ' ') == NULL) {
            snprintf(rtsp->base, sizeof(rtsp->base), "%s", value);
        }
        payload_type = describe(rtsp, body);
        if (payload_type < 0 || !control_url(rtsp)) {
            fail(rtsp, payload_type < 0 ? "no_h264_video" : "invalid_response");
        } else if (!c300x_livecam_rtp_init(&rtsp->rtp, payload_type, rtsp->sink, rtsp->context)) {
            fail(rtsp, "out_of_memory");
        } else {
            request(rtsp, SETTING_UP, "SETUP", rtsp->control, "Transport: RTP/AVP/TCP;unicast;interleaved=0-1\r\n");
        }
        break;
    case SETTING_UP:
        if (!header(text, "Session", value, sizeof(value)) || strcspn(value, "; ") == 0
            || strcspn(value, "; ") >= sizeof(rtsp->session)) {
            fail(rtsp, "invalid_response");
            break;
        }
        memcpy(rtsp->session, value, strcspn(value, "; "));
        rtsp->session[strcspn(value, "; ")] = '\0';
        if (header(text, "Transport", value, sizeof(value)) && strstr(value, "interleaved=") != NULL) {
            rtsp->channel = atoi(strstr(value, "interleaved=") + 12) & 0xff;
        }
        request(rtsp, STARTING, "PLAY", rtsp->base, "Range: npt=0.000-\r\n");
        break;
    case STARTING:
        rtsp->state = STREAMING;
        rtsp->deadline_ms = c300x_monotonic_ms() + STALL_MS;
        rtsp->keepalive_ms = c300x_monotonic_ms() + KEEPALIVE_MS;
        c300x_livecam_rtp_parameter_sets(&rtsp->rtp, rtsp->sets);
        break;
    default:
        break;
    }
}

/* Whole packets and replies at the start of what has arrived. */
static void consume(struct c300x_livecam_rtsp *rtsp)
{
    size_t at = 0;

    while (rtsp->state != IDLE && at < rtsp->in_used) {
        unsigned char *data = rtsp->in + at;
        size_t have = rtsp->in_used - at, size, body = 0;
        char *end, saved, length[16];

        if (data[0] == '$') {
            size = have >= 4 ? 4 + (((size_t)data[2] << 8) | data[3]) : 4;
            if (have < size) {
                break;
            }
            if (rtsp->state == STREAMING && data[1] == rtsp->channel) {
                rtsp->deadline_ms = c300x_monotonic_ms() + STALL_MS;
                c300x_livecam_rtp_packet(&rtsp->rtp, data + 4, size - 4);
            }
            at += size;
            continue;
        }
        rtsp->in[rtsp->in_used] = '\0';
        end = strstr((char *)data, "\r\n\r\n");
        if (end == NULL) {
            if (have >= TEXT_MAX || memchr(data, '\0', have) != NULL) {
                fail(rtsp, "invalid_response");
            }
            break;
        }
        size = (size_t)(end + 4 - (char *)data);
        saved = end[2];
        end[2] = '\0';
        if (header((char *)data, "Content-Length", length, sizeof(length))) {
            /* Plain decimal digits, few enough that the sum below cannot wrap. */
            size_t digits = strspn(length, "0123456789");
            body = digits > 0 && digits <= 5 && length[digits] == '\0' ? strtoul(length, NULL, 10) : TEXT_MAX + 1;
        }
        end[2] = saved;
        if (size + body > TEXT_MAX) {
            fail(rtsp, "invalid_response");
            break;
        }
        if (have < size + body) {
            break;
        }
        saved = (char)data[size + body];
        data[size + body] = '\0';
        end[2] = '\0';
        reply(rtsp, (char *)data, (char *)data + size);
        if (rtsp->state == IDLE) {
            return;
        }
        end[2] = '\r';
        data[size + body] = (unsigned char)saved;
        at += size + body;
    }
    if (rtsp->state != IDLE) {
        memmove(rtsp->in, rtsp->in + at, rtsp->in_used - at);
        rtsp->in_used -= at;
    }
}

void c300x_livecam_rtsp_tick(struct c300x_livecam_rtsp *rtsp, const struct pollfd *fd)
{
    long long now = c300x_monotonic_ms();
    int ready = fd->fd == rtsp->fd ? fd->revents : 0;

    if (rtsp->state == IDLE) {
        return;
    }
    if (rtsp->state == CONNECTING) {
        int error = 0;
        socklen_t len = sizeof(error);
        if (ready != 0) {
            if (getsockopt(rtsp->fd, SOL_SOCKET, SO_ERROR, &error, &len) != 0 || error != 0) {
                fail(rtsp, "unreachable");
            } else {
                request(rtsp, DESCRIBING, "DESCRIBE", rtsp->url, "Accept: application/sdp\r\n");
            }
        }
    } else if (ready != 0) {
        /* A camera's burst does not hold the agent's other work up. */
        for (int round = 0; round < 8 && rtsp->state != IDLE; round++) {
            ssize_t size = recv(rtsp->fd, rtsp->in + rtsp->in_used, IN_SIZE - 1 - rtsp->in_used, MSG_DONTWAIT);
            if (size > 0) {
                rtsp->in_used += (size_t)size;
                consume(rtsp);
            } else if (size == 0 || (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)) {
                fail(rtsp, "closed");
            } else {
                break;
            }
        }
    }
    if (rtsp->state == IDLE) {
        return;
    }
    if (now >= rtsp->deadline_ms) {
        fail(rtsp, rtsp->state == CONNECTING ? "unreachable" : rtsp->state == STREAMING ? "stalled" : "timeout");
    } else if (rtsp->state == STREAMING && now >= rtsp->keepalive_ms) {
        rtsp->keepalive_ms = now + KEEPALIVE_MS;
        request(rtsp, STREAMING, "OPTIONS", rtsp->base, "");
    }
}
