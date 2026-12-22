#include "overlay_guard.h"

#include "overlay.h"
#include "pthread_compat.h"
#include "time_util.h"

#include <dirent.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define LOOK_SECONDS 10
/* BtClass on the C300X, BtClass100 on the C100X. */
#define DISPLAY_PROGRAM "/home/bticino/bin/gui/BtClass"

static long display_pid(void)
{
    DIR *proc = opendir("/proc");
    struct dirent *item;
    long found = 0;

    if (proc == NULL) {
        return 0;
    }
    while (found == 0 && (item = readdir(proc)) != NULL) {
        char path[48], exe[256];
        size_t digits = strspn(item->d_name, "0123456789");
        ssize_t len;
        if (digits == 0 || digits > 10 || item->d_name[digits] != '\0') {
            continue;
        }
        snprintf(path, sizeof(path), "/proc/%.10s/exe", item->d_name);
        len = readlink(path, exe, sizeof(exe) - 1);
        if (len >= (ssize_t)strlen(DISPLAY_PROGRAM) && memcmp(exe, DISPLAY_PROGRAM, strlen(DISPLAY_PROGRAM)) == 0) {
            found = strtol(item->d_name, NULL, 10);
        }
    }
    closedir(proc);
    return found;
}

int c300x_overlay_watch_step(struct c300x_overlay_watch *watch, long pid, long long now_ms)
{
    if (pid == 0 || pid != watch->pid) {
        watch->pid = pid;
        watch->since_ms = now_ms;
        return 0;
    }
    return now_ms - watch->since_ms >= C300X_OVERLAY_READY_MS;
}

static void *guard_main(void *unused)
{
    struct c300x_overlay_watch watch = {0, 0};

    (void)unused;
    while (!c300x_overlay_watch_step(&watch, display_pid(), c300x_monotonic_ms())) {
        sleep(LOOK_SECONDS);
    }
    c300x_overlay_confirm();
    return NULL;
}

void c300x_overlay_guard_start(void)
{
    pthread_t thread;

    if (pthread_create(&thread, NULL, guard_main, NULL) == 0) {
        (void)pthread_detach(thread);
    }
}
