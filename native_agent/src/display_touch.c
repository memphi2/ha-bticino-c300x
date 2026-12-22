#ifdef __arm__
#ifndef _LARGEFILE64_SOURCE
#define _LARGEFILE64_SOURCE 1
#endif
#endif

#include "display_touch.h"

#include "device_file.h"
#include "device_patch_io.h"
#include "file_atomic.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* preload/swipe_threshold_blob.S; weak, so a build without it reports it missing. */
extern const unsigned char c300x_swipe_threshold_so[] __attribute__((weak));
extern const unsigned char c300x_swipe_threshold_so_end[] __attribute__((weak));

static int same_file(const char *path, const unsigned char *data, size_t len)
{
    unsigned char *current = NULL;
    size_t current_len = 0;
    int same = c300x_patch_file_size_matches(path, len) && c300x_patch_read_file(path, &current, &current_len)
        && current_len == len && memcmp(current, data, len) == 0;

    free(current);
    return same;
}

/* 1: path holds the library; changed tells whether it was written now. */
static int write_library(const char *path, int *changed, const char **error)
{
    size_t len;

    *changed = 0;
    if (c300x_swipe_threshold_so == NULL || c300x_swipe_threshold_so_end == NULL
        || (uintptr_t)c300x_swipe_threshold_so_end <= (uintptr_t)c300x_swipe_threshold_so) {
        *error = "library_missing";
        return 0;
    }
    len = (size_t)((uintptr_t)c300x_swipe_threshold_so_end - (uintptr_t)c300x_swipe_threshold_so);
    if (same_file(path, c300x_swipe_threshold_so, len)) {
        return 1;
    }
    if (!c300x_write_atomic(path, c300x_swipe_threshold_so, len, 0644, 0) || !c300x_device_file_sync_parents(path)) {
        *error = "library_not_written";
        return 0;
    }
    *changed = 1;
    return 1;
}

int c300x_display_touch_cli(int argc, char **argv)
{
    const char *error = "";
    int changed;

    if (argc != 2 || strcmp(argv[0], "library") != 0 || argv[1][0] == '\0') {
        fprintf(stderr, "usage: --display-touch library PATH\n");
        return 2;
    }
    if (!write_library(argv[1], &changed, &error)) {
        printf("{\"ok\":false,\"error\":\"%s\"}\n", error);
        return 1;
    }
    printf("{\"ok\":true,\"changed\":%s}\n", changed ? "true" : "false");
    return 0;
}
