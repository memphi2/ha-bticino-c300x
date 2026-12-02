#include "view_start_failure.h"

#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <sys/time.h>
#include <time.h>

#include "json_util.h"
#include "media_unit.h"
#include "station_view_unit.h"
#include "string_util.h"
#include "video_rtsp.h"

#define CODE_LEN 64

struct start_failure {
    char code[CODE_LEN];
    char at[24];
    char address[C300X_MEDIA_DEVADDR_LEN];
};

static pthread_mutex_t failure_mutex = PTHREAD_MUTEX_INITIALIZER;
static struct start_failure failures[C300X_VIEW_START_PATHS];

static void note(enum c300x_view_start_path path, const char *code, const char *address)
{
    struct timeval now;
    struct tm utc;

    gettimeofday(&now, NULL);
    gmtime_r(&now.tv_sec, &utc);
    pthread_mutex_lock(&failure_mutex);
    snprintf(failures[path].code, sizeof(failures[path].code), "%s", code);
    snprintf(failures[path].address, sizeof(failures[path].address), "%s", address);
    strftime(failures[path].at, sizeof(failures[path].at), "%Y-%m-%dT%H:%M:%SZ", &utc);
    pthread_mutex_unlock(&failure_mutex);
}

void c300x_view_start_ok(enum c300x_view_start_path path)
{
    pthread_mutex_lock(&failure_mutex);
    memset(&failures[path], 0, sizeof(failures[path]));
    pthread_mutex_unlock(&failure_mutex);
}

void c300x_view_start_fixed_failed(const char *code, const char *address)
{
    note(C300X_VIEW_START_FIXED, code, address);
}

void c300x_view_start_failed(struct c300x_video *video, const char *code, const char *target)
{
    char where[C300X_MEDIA_DEVADDR_LEN] = "";

    (void)c300x_media_target_decode(target, where, sizeof(where));
    c300x_video_bridge_set_error(video, code);
    note(C300X_VIEW_START_STATION, code, where);
}

void c300x_view_start_sip_failed(struct c300x_video *video, const char *reason, const char *target)
{
    char sip_error[CODE_LEN], where[C300X_MEDIA_DEVADDR_LEN] = "";

    if (strcmp(reason, "answer_481") == 0) {
        (void)c300x_media_target_decode(target, where, sizeof(where));
        for (char *p = where; *p != '\0'; p++) {
            if (*p == '#') *p = '_';
        }
        snprintf(sip_error, sizeof(sip_error), C300X_VIEW_UNIT_NO_ANSWER ":%s", where);
        c300x_video_bridge_unit_no_answer(video, target);
    } else {
        snprintf(sip_error, sizeof(sip_error), "ondemand_sip_setup_failed:%s", reason);
    }
    c300x_view_start_failed(video, sip_error, target);
    if (strcmp(reason, "answer_486") == 0) {
        c300x_video_bridge_station_busy(video);
    }
}

static int failure_json(const struct start_failure *failure, char *out, size_t out_len, size_t *used)
{
    char code[C300X_JSON_QUOTED_LEN(CODE_LEN)], at[C300X_JSON_QUOTED_LEN(24)];
    char address[C300X_JSON_QUOTED_LEN(C300X_MEDIA_DEVADDR_LEN)];

    if (failure->code[0] == '\0') return c300x_appendf(out, out_len, used, "null");
    return c300x_appendf(out, out_len, used, "{\"code\":%s,\"at\":%s,\"address\":%s}",
                         c300x_json_string(failure->code, code, sizeof(code)),
                         c300x_json_string(failure->at, at, sizeof(at)),
                         c300x_json_string_or_null(failure->address, address, sizeof(address)));
}

int c300x_view_start_json(const struct c300x_config *config, char *out, size_t out_len)
{
    char standard[C300X_MEDIA_DEVADDR_LEN], target[C300X_MEDIA_TARGET_LEN], where[C300X_MEDIA_DEVADDR_LEN];
    char dial[C300X_JSON_QUOTED_LEN(C300X_MEDIA_DEVADDR_LEN)];
    struct start_failure copy[C300X_VIEW_START_PATHS];
    size_t used = 0;

    c300x_station_view_unit(config, standard, sizeof(standard));
    c300x_media_unit_station(standard, target, sizeof(target));
    if (c300x_media_target_decode(target, where, sizeof(where)) < 0) where[0] = '\0';
    pthread_mutex_lock(&failure_mutex);
    memcpy(copy, failures, sizeof(copy));
    pthread_mutex_unlock(&failure_mutex);
    if (c300x_appendf(out, out_len, &used, "\"station_dial\":%s,\"last_start_failure\":{\"station\":",
                      c300x_json_string_or_null(where, dial, sizeof(dial)))
        && failure_json(&copy[C300X_VIEW_START_STATION], out, out_len, &used)
        && c300x_appendf(out, out_len, &used, ",\"fixed\":")
        && failure_json(&copy[C300X_VIEW_START_FIXED], out, out_len, &used)
        && c300x_appendf(out, out_len, &used, "}")) {
        return 1;
    }
    snprintf(out, out_len, "\"station_dial\":null,\"last_start_failure\":null");
    return 0;
}
