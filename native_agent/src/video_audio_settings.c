#include "video_audio_settings.h"

#include "audio_level.h"
#include "audio_notch.h"
#include "http_util.h"
#include "json_util.h"

#include <stdio.h>
#include <string.h>

#define C300X_DOORSTATION_AUDIO_SETTINGS_PATH "/api/v1/video/doorbell/audio"

bool c300x_parse_audio_level_request(const char *body, int *door_level_db, int *fine_gain_db, int *hum_filter)
{
    char name[8];
    int door;
    int fine;
    int hum;

    if (body == NULL || !c300x_json_object_valid(body)
        || c300x_json_int_field_checked(body, "door_level_db", &door) != 1
        || c300x_json_int_field_checked(body, "fine_gain_db", &fine) != 1
        || c300x_json_string_field_checked(body, "hum_filter", name, sizeof(name)) != 1
        || (hum = c300x_hum_filter_parse(name)) < 0
        || !c300x_audio_level_valid(door, fine)) {
        return false;
    }
    *door_level_db = door;
    *fine_gain_db = fine;
    *hum_filter = hum;
    return true;
}

bool c300x_parse_hum_notch_request(const char *body, int *step_mhz, int *top_hz)
{
    const char *value;
    int step;
    int top;

    if (body == NULL || !c300x_json_object_valid(body)) {
        return false;
    }
    /* The document is valid: a value that starts with null is null. */
    if (!c300x_json_find_member(body, body + strlen(body), "hum_notch", &value) || strncmp(value, "null", 4) == 0) {
        *step_mhz = 0;
        *top_hz = 0;
        return true;
    }
    if (*value != '{' || c300x_json_int_field_checked(value, "step_mhz", &step) != 1
        || c300x_json_int_field_checked(value, "top_hz", &top) != 1 || !c300x_notch_bank_valid(step, top)) {
        return false;
    }
    *step_mhz = step;
    *top_hz = top;
    return true;
}

static void handle_audio_settings(int client_fd, const char *request_body)
{
    char level[C300X_AUDIO_LEVEL_JSON_MAX];
    char response[C300X_AUDIO_LEVEL_JSON_MAX + 48];
    int door;
    int fine;
    int hum;
    int step;
    int top;

    if (!c300x_parse_audio_level_request(request_body, &door, &fine, &hum)
        || !c300x_parse_hum_notch_request(request_body, &step, &top)) {
        c300x_http_send_json(client_fd, 400, "Bad Request", "{\"ok\":false,\"error\":\"invalid_audio_level\"}\n");
        return;
    }
    if (!c300x_audio_level_set(door, fine, hum) || !c300x_audio_level_set_notch(step, top)) {
        c300x_http_send_json(client_fd, 409, "Conflict", "{\"ok\":false,\"error\":\"audio_level_not_applied\"}\n");
        return;
    }
    if (c300x_audio_level_json(level, sizeof(level)) == 0) {
        snprintf(level, sizeof(level), "null");
    }
    snprintf(response, sizeof(response), "{\"ok\":true,\"audio_level\":%s}\n", level);
    c300x_http_send_json(client_fd, 200, "OK", response);
}

bool c300x_try_handle_doorbell_video_audio_settings_route(
    int client_fd,
    const char *method,
    const char *path,
    const char *request_body
)
{
    if (strcmp(method, "POST") != 0 || strcmp(path, C300X_DOORSTATION_AUDIO_SETTINGS_PATH) != 0) {
        return false;
    }
    handle_audio_settings(client_fd, request_body);
    return true;
}
