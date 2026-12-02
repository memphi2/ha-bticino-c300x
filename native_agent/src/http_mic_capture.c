#include "http_mic_capture.h"
#include "http_util.h"
#include "mic_capture_device.h"
#include "mic_cue.h"

#include <stdio.h>
#include <string.h>

#define ROOT "/api/v1/mic"
#define ANNOUNCE_PLAY "/api/v1/announcements" "/actions/play"

static int refuse(int fd, int status, const char *reason, const char *error)
{
    char body[96];

    snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"%s\"}\n", error);
    c300x_http_send_json(fd, status, reason, body);
    return 1;
}

static int reply(const struct c300x_mic_capture *mic, int fd)
{
    char body[256];

    c300x_mic_capture_status_json(mic, body, sizeof(body));
    c300x_http_send_json(fd, 200, "OK", body);
    return 1;
}

int c300x_http_mic_capture_route(struct c300x_mic_capture *mic, const struct c300x_announce *announce,
    struct c300x_video *video, int fd, const struct request *request)
{
    const char *action = &request->path[sizeof(ROOT) - 1];
    const char *error = "";
    char name[48];
    int post = strcmp(request->method, "POST") == 0, cue = 0;

    /* One owner of the sound path: no sound is played into a capture or its setting back. */
    if (post && strcmp(request->path, ANNOUNCE_PLAY) == 0 && c300x_mic_capture_busy(mic)) {
        return refuse(fd, 409, "Conflict", "announcement_busy");
    }
    if (strncmp(request->path, ROOT, sizeof(ROOT) - 1) != 0 || (action[0] != '\0' && action[0] != '/')) {
        return 0;
    }
    if (action[0] == '\0' && strcmp(request->method, "GET") == 0) {
        return reply(mic, fd);
    }
    if (!post) {
        return 0;
    }
    if (strcmp(action, "/actions/stop") == 0) {
        c300x_mic_capture_stop(mic);
        return reply(mic, fd);
    }
    if (strcmp(action, "/actions/start") != 0) {
        return 0;
    }
    if (!c300x_mic_cue_request(request->body, &cue)) {
        return refuse(fd, 400, "Bad Request", "mic_invalid_request");
    }
    /* On success the answer is the capture's: the sound, or why there is none. */
    if (c300x_mic_capture_start(mic, announce, video, fd, cue, &error)) {
        return 1;
    }
    snprintf(name, sizeof(name), "mic_%s", error);
    return strcmp(error, "start_failed") == 0 ? refuse(fd, 500, "Internal Server Error", name)
        : refuse(fd, 409, "Conflict", name);
}
