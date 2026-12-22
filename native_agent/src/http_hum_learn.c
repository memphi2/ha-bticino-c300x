#include "http_hum_learn.h"

#include "http_util.h"
#include "hum_learn.h"
#include "json_util.h"

#include <stdio.h>
#include <string.h>

#define LEARN_PATH "/api/v1/video/doorbell/audio/actions/learn-hum"
#define LEARNING_PATH "/api/v1/video/doorbell/audio/hum-learning"

bool c300x_parse_hum_learn_request(const char *body, int *seconds)
{
    int value = C300X_HUM_LEARN_SECONDS_DEFAULT;

    if (body != NULL && body[strspn(body, " \t\r\n")] != '\0'
        && (!c300x_json_object_valid(body) || c300x_json_int_field_checked(body, "seconds", &value) < 0
            || value < C300X_HUM_LEARN_SECONDS_MIN || value > C300X_HUM_LEARN_SECONDS_MAX)) {
        return false;
    }
    *seconds = value;
    return true;
}

static void send_learning(int client_fd, int status, const char *text)
{
    char learning[C300X_HUM_LEARN_JSON_MAX];
    char response[C300X_HUM_LEARN_JSON_MAX + 48];

    if (c300x_hum_learn_json(learning, sizeof(learning)) == 0) {
        snprintf(learning, sizeof(learning), "null");
    }
    snprintf(response, sizeof(response), "{\"ok\":true,\"hum_learning\":%s}\n", learning);
    c300x_http_send_json(client_fd, status, text, response);
}

static void learn_hum(int client_fd, struct c300x_video *video, const char *request_body)
{
    int seconds;

    if (!c300x_parse_hum_learn_request(request_body, &seconds)) {
        c300x_http_send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_seconds\"}\n");
        return;
    }
    if (video == NULL) {
        c300x_http_send_json(client_fd, 503, "Service Unavailable", "{\"ok\":false,\"error\":\"video_unavailable\"}\n");
        return;
    }
    switch (c300x_hum_learn_start(video, seconds)) {
    case C300X_HUM_LEARN_STARTED:
        send_learning(client_fd, 202, "Accepted");
        break;
    case C300X_HUM_LEARN_BUSY:
        c300x_http_send_json(client_fd, 409, "Conflict", "{\"ok\":false,\"error\":\"hum_learn_busy\"}\n");
        break;
    case C300X_HUM_LEARN_NO_THREAD:
        c300x_http_send_json(client_fd, 503, "Service Unavailable",
            "{\"ok\":false,\"error\":\"hum_learn_start_failed\"}\n");
        break;
    }
}

bool c300x_http_hum_learn_route(int client_fd, struct c300x_video *video, const char *method, const char *path,
                                const char *request_body)
{
    if (strcmp(method, "POST") == 0 && strcmp(path, LEARN_PATH) == 0) {
        learn_hum(client_fd, video, request_body);
        return true;
    }
    if (strcmp(method, "GET") == 0 && strcmp(path, LEARNING_PATH) == 0) {
        send_learning(client_fd, 200, "OK");
        return true;
    }
    return false;
}
