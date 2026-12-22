#ifdef __arm__
#ifndef _LARGEFILE64_SOURCE
#define _LARGEFILE64_SOURCE 1
#endif
#endif

#include "portal_saves.h"

#include "device_detect.h"
#include "device_file.h"
#include "device_patch_io.h"
#include "file_atomic.h"
#include "file_stat.h"
#include "overlay.h"
#include "overlay_store.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

#define LIBRARY_NAME "c300x-unchanged-save.so"
#define SCRIPT_MAX 1024

/* preload/unchanged_save_blob.S; weak, so a build without it reports it missing. */
extern const unsigned char c300x_unchanged_save_so[] __attribute__((weak));
extern const unsigned char c300x_unchanged_save_so_end[] __attribute__((weak));

static const char *program_path(void)
{
    const char *path = getenv("C300X_PORTAL_PROGRAM");
    return path != NULL && path[0] != '\0' ? path : "/home/bticino/bin/bt_mhportal";
}

static int fail(char *error, size_t error_len, const char *code)
{
    if (error != NULL && error_len > 0) {
        snprintf(error, error_len, "%s", code);
    }
    return 0;
}

static int same_file(const char *path, const void *data, size_t len)
{
    unsigned char *current = NULL;
    size_t current_len = 0;
    int same = c300x_patch_read_file(path, &current, &current_len)
        && current_len == len && memcmp(current, data, len) == 0;

    free(current);
    return same;
}

static int write_library(const char *path, char *error, size_t error_len)
{
    size_t len;

    if (c300x_unchanged_save_so == NULL || c300x_unchanged_save_so_end == NULL
        || (uintptr_t)c300x_unchanged_save_so_end <= (uintptr_t)c300x_unchanged_save_so) {
        return fail(error, error_len, "library_missing");
    }
    len = (size_t)((uintptr_t)c300x_unchanged_save_so_end - (uintptr_t)c300x_unchanged_save_so);
    if (same_file(path, c300x_unchanged_save_so, len)) {
        return 1;
    }
    if (!c300x_write_atomic(path, c300x_unchanged_save_so, len, 0644, 0) || !c300x_device_file_sync_parents(path)) {
        return fail(error, error_len, "library_not_written");
    }
    return 1;
}

int c300x_portal_saves_start(char *error, size_t error_len)
{
    char library[C300X_OVERLAY_PATH], stock[C300X_OVERLAY_PATH], script[SCRIPT_MAX], put_error[48] = "";
    const char *program = program_path();
    c300x_file_stat st;
    int len;

    if (c300x_link_stat(program, &st) != 0 || !S_ISREG(st.st_mode)) {
        return 1;
    }
    if (!c300x_device_identity_allows_writes()) {
        return fail(error, error_len, "device_identity_mismatch");
    }
    if (!c300x_overlay_agent_path(LIBRARY_NAME, library, sizeof(library))
        || !c300x_overlay_original_path(program, stock, sizeof(stock))) {
        return fail(error, error_len, "path_too_long");
    }
    if (!write_library(library, error, error_len)) {
        return 0;
    }
    /* exec -a keeps the name the station started the program with. */
    len = snprintf(script, sizeof(script),
                   "#!/bin/sh\n"
                   "export LD_PRELOAD=\"%s${LD_PRELOAD:+ $LD_PRELOAD}\"\n"
                   "exec -a \"$0\" \"%s\" \"$@\"\n",
                   library, stock);
    if (len <= 0 || (size_t)len >= sizeof(script)) {
        return fail(error, error_len, "path_too_long");
    }
    if (same_file(program, script, (size_t)len)) {
        return 1;
    }
    if (!c300x_overlay_put(program, script, (size_t)len, put_error, sizeof(put_error))) {
        if (strcmp(put_error, "overlay_held") == 0 || strcmp(put_error, "overlay_takeover_pending") == 0) {
            return 1;
        }
        return fail(error, error_len, put_error[0] != '\0' ? put_error : "overlay_failed");
    }
    return 1;
}

int c300x_portal_saves_cli(int argc, char **argv)
{
    char error[48] = "";

    if (argc != 1 || strcmp(argv[0], "start") != 0) {
        fprintf(stderr, "usage: --portal-saves start\n");
        return 2;
    }
    if (!c300x_portal_saves_start(error, sizeof(error))) {
        printf("{\"ok\":false,\"error\":\"%s\"}\n", error);
        return 1;
    }
    puts("{\"ok\":true}");
    return 0;
}
