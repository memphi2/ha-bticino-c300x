#include "wifi_worker.h"

#include "device_detect.h"
#include "pthread_compat.h"

#include <limits.h>
#include <pthread.h>
#include <stdio.h>
#include <string.h>

#define WIFI_WORKER_STACK (128 * 1024)

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t wake = PTHREAD_COND_INITIALIZER;
static int started, start_failed;
static int want_read, want_enforce, want_write = -1;
static int have_reading;
static struct c300x_wifi_link reading;
static long long next_check_ms;
/* Worker only. */
static int last_failed;

static void note(int ok, int changed)
{
    if (ok && changed) fprintf(stderr, "wifi: power save turned off\n");
    if (!ok && !last_failed) fprintf(stderr, "wifi: power save could not be turned off\n");
    last_failed = !ok;
}

static void *worker(void *unused)
{
    (void)unused;
    for (;;) {
        struct c300x_wifi_link link;
        pthread_mutex_lock(&lock);
        while (!want_read && !want_enforce && want_write < 0) pthread_cond_wait(&wake, &lock);
        int target = want_write, enforce = want_enforce;
        want_write = -1;
        want_enforce = want_read = 0;
        pthread_mutex_unlock(&lock);

        if (target >= 0) {
            int ok = c300x_wifi_set_power_save(target, &link);
            if (!target) note(ok, ok);
        }
        if (enforce) {
            if (c300x_wifi_read_power_save(&link) && link.power_save == 0) note(1, 0);
            else note(c300x_wifi_set_power_save(0, &link), 1);
        }
        (void)c300x_wifi_read(&link);
        pthread_mutex_lock(&lock);
        reading = link;
        have_reading = 1;
        pthread_mutex_unlock(&lock);
    }
    return NULL;
}

/* Called with lock held. */
static void start_locked(void)
{
    pthread_t thread;
    pthread_attr_t attr;
    if (started) return;
    int status = pthread_attr_init(&attr);
    if (!status) {
        status = pthread_attr_setstacksize(&attr, WIFI_WORKER_STACK);
        if (!status) status = pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
        if (!status) status = pthread_create(&thread, &attr, worker, NULL);
        pthread_attr_destroy(&attr);
    }
    started = !status;
    if (status && !start_failed) fprintf(stderr, "wifi: worker could not start\n");
    start_failed = status != 0;
}

void c300x_wifi_snapshot(struct c300x_wifi_link *link)
{
    pthread_mutex_lock(&lock);
    if (have_reading) {
        *link = reading;
    } else {
        memset(link, 0, sizeof(*link));
        link->power_save = -1;
    }
    pthread_mutex_unlock(&lock);
}

void c300x_wifi_request_read(void)
{
    pthread_mutex_lock(&lock);
    start_locked();
    want_read = 1;
    pthread_cond_signal(&wake);
    pthread_mutex_unlock(&lock);
}

int c300x_wifi_request_power_save(int enabled)
{
    pthread_mutex_lock(&lock);
    start_locked();
    want_write = enabled ? 1 : 0;
    /* A queued check must not undo a write back to the stock setting. */
    if (enabled) want_enforce = 0;
    pthread_cond_signal(&wake);
    int running = started;
    pthread_mutex_unlock(&lock);
    return running;
}

int c300x_wifi_power_save_tick(const struct c300x_config *config, long long now_ms)
{
    if (config->wifi_power_save) return -1;
    if (now_ms >= next_check_ms) {
        next_check_ms = now_ms + config->system_metrics_sample_interval_seconds * 1000LL;
        if (c300x_device_identity_allows_writes()) {
            pthread_mutex_lock(&lock);
            start_locked();
            want_enforce = 1;
            pthread_cond_signal(&wake);
            pthread_mutex_unlock(&lock);
        }
    }
    long long remaining = next_check_ms - now_ms;
    return remaining > INT_MAX ? INT_MAX : (int)remaining;
}
