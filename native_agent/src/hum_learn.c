#include "hum_learn.h"

#include "hum_analysis.h"
#include "hum_tap.h"
#include "json_util.h"
#include "media_bridge.h"
#include "pthread_compat.h"
#include "time_util.h"
#include "video_rtsp.h"

#include <stdio.h>
#include <string.h>
#include <unistd.h>

/* How often the worker drains the tap and looks for a ring call: the tap
 * holds about a second. */
#ifndef HUM_LEARN_POLL_MS
#define HUM_LEARN_POLL_MS 100
#endif
/* No sound at all this long after the start: no_audio. */
#ifndef HUM_LEARN_FIRST_AUDIO_MS
#define HUM_LEARN_FIRST_AUDIO_MS 15000
#endif
/* The sound stopped this long once it flowed: interrupted. */
#ifndef HUM_LEARN_AUDIO_GAP_MS
#define HUM_LEARN_AUDIO_GAP_MS 3000
#endif
#define DRAIN_SAMPLES 1024
/* As the media operations of the API: the worker may start a view. */
#define WORKER_STACK (1024 * 1024)

enum state { IDLE, RUNNING, DONE, FAILED };

static const char *const state_names[] = {"idle", "running", "done", "failed"};

static pthread_mutex_t learn_lock = PTHREAD_MUTEX_INITIALIZER;

static struct {
    enum state state;
    const char *error;
    int seconds;
    long collected;
    int stop;
    int joinable;
    pthread_t thread;
    struct c300x_hum_result result;
} learn;

static int door_media_running(struct c300x_video *video)
{
    struct c300x_video_status status;

    c300x_video_status(video, &status);
    return status.bridge_media_active || status.media_starting;
}

/* Collects the sound until enough has come; NULL then, else the error. */
static const char *collect(struct c300x_video *video, struct c300x_hum_welch *welch, long wanted)
{
    int16_t chunk[DRAIN_SAMPLES];
    long long started = c300x_monotonic_ms();
    long long heard = 0;
    long collected = 0;

    for (;;) {
        long long now;
        size_t got;
        int stop;

        usleep(HUM_LEARN_POLL_MS * 1000);
        pthread_mutex_lock(&learn_lock);
        stop = learn.stop;
        pthread_mutex_unlock(&learn_lock);
        /* A ring always wins: its sound is not the door at rest. */
        if (stop || c300x_media_ring_call_active(video)) {
            return "interrupted";
        }
        now = c300x_monotonic_ms();
        while (collected < wanted && (got = c300x_hum_tap_take(chunk, DRAIN_SAMPLES)) > 0) {
            if ((long)got > wanted - collected) {
                got = (size_t)(wanted - collected);
            }
            c300x_hum_welch_add(welch, chunk, got);
            collected += (long)got;
            heard = now;
        }
        pthread_mutex_lock(&learn_lock);
        learn.collected = collected;
        pthread_mutex_unlock(&learn_lock);
        if (collected >= wanted) {
            return NULL;
        }
        if (heard == 0 && now - started >= HUM_LEARN_FIRST_AUDIO_MS) {
            return "no_audio";
        }
        if (heard != 0 && now - heard >= HUM_LEARN_AUDIO_GAP_MS) {
            return "interrupted";
        }
    }
}

static void *worker(void *argument)
{
    struct c300x_video *video = argument;
    struct c300x_hum_welch welch;
    struct c300x_hum_result result;
    unsigned long generation = 0;
    const char *error = NULL;
    int own = 0;
    long wanted;

    memset(&result, 0, sizeof(result));
    pthread_mutex_lock(&learn_lock);
    wanted = (long)learn.seconds * C300X_HUM_RATE;
    pthread_mutex_unlock(&learn_lock);
    if (!c300x_hum_welch_open(&welch) || !c300x_hum_tap_open()) {
        error = "out_of_memory";
    } else if (!door_media_running(video)) {
        /* What an activation with sound does, then the view itself. */
        own = c300x_video_activate(video, 1, NULL) && c300x_media_own_view_start(video, &generation);
        if (!own) {
            error = c300x_media_ring_call_active(video) ? "interrupted" : "media_start_failed";
        }
    }
    if (error == NULL) {
        error = collect(video, &welch, wanted);
    }
    c300x_hum_tap_close();
    if (own) {
        c300x_media_own_view_stop(video, generation);
    }
    if (error == NULL) {
        c300x_hum_analyze(&welch, &result);
    }
    c300x_hum_welch_close(&welch);
    pthread_mutex_lock(&learn_lock);
    learn.state = error == NULL ? DONE : FAILED;
    learn.error = error;
    learn.result = result;
    pthread_mutex_unlock(&learn_lock);
    return NULL;
}

static int call_running(struct c300x_video *video)
{
    struct c300x_video_status status;

    c300x_video_status(video, &status);
    return status.ring_call_active || status.ring_media_active || status.home_call_active
        || status.home_call_running;
}

enum c300x_hum_learn_start c300x_hum_learn_start(struct c300x_video *video, int seconds)
{
    pthread_attr_t attr;
    int status;

    /* Starts come from the HTTP loop only: none can come in between. */
    if (call_running(video)) {
        return C300X_HUM_LEARN_BUSY;
    }
    pthread_mutex_lock(&learn_lock);
    if (learn.state == RUNNING) {
        pthread_mutex_unlock(&learn_lock);
        return C300X_HUM_LEARN_BUSY;
    }
    if (learn.joinable) {
        /* The last worker has ended: its state says so. */
        pthread_join(learn.thread, NULL);
        learn.joinable = 0;
    }
    learn.state = RUNNING;
    learn.error = NULL;
    learn.seconds = seconds;
    learn.collected = 0;
    learn.stop = 0;
    memset(&learn.result, 0, sizeof(learn.result));
    status = pthread_attr_init(&attr);
    if (status == 0) {
        status = pthread_attr_setstacksize(&attr, WORKER_STACK);
        if (status == 0) {
            status = pthread_create(&learn.thread, &attr, worker, video);
        }
        pthread_attr_destroy(&attr);
    }
    learn.joinable = status == 0;
    if (status != 0) {
        learn.state = IDLE;
    }
    pthread_mutex_unlock(&learn_lock);
    return status == 0 ? C300X_HUM_LEARN_STARTED : C300X_HUM_LEARN_NO_THREAD;
}

size_t c300x_hum_learn_json(char *out, size_t out_len)
{
    char error[48];
    char result[160] = "null";
    int written;

    pthread_mutex_lock(&learn_lock);
    if (learn.state == DONE && learn.result.found) {
        snprintf(result, sizeof(result),
            "{\"step_mhz\":%d,\"top_hz\":%d,\"lines\":%d,\"strongest_db\":%.1f,\"reduction_db\":%.1f}",
            learn.result.step_mhz, learn.result.top_hz, learn.result.lines, learn.result.strongest_db,
            learn.result.reduction_db);
    } else if (learn.state == DONE) {
        snprintf(result, sizeof(result),
            "{\"step_mhz\":null,\"top_hz\":null,\"lines\":0,\"strongest_db\":0.0,\"reduction_db\":0.0}");
    }
    written = snprintf(out, out_len, "{\"state\":\"%s\",\"error\":%s,\"seconds\":%ld,\"result\":%s}",
        state_names[learn.state], c300x_json_string_or_null(learn.error, error, sizeof(error)),
        learn.collected / C300X_HUM_RATE, result);
    pthread_mutex_unlock(&learn_lock);
    return written > 0 && (size_t)written < out_len ? (size_t)written : 0;
}

void c300x_hum_learn_close(void)
{
    pthread_t thread;
    int joinable;

    pthread_mutex_lock(&learn_lock);
    learn.stop = 1;
    joinable = learn.joinable;
    thread = learn.thread;
    learn.joinable = 0;
    pthread_mutex_unlock(&learn_lock);
    if (joinable) {
        pthread_join(thread, NULL);
    }
}
