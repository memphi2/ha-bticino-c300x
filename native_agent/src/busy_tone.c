#ifdef __arm__
#ifndef _LARGEFILE64_SOURCE
#define _LARGEFILE64_SOURCE 1
#endif
#endif

#include "busy_tone.h"

#include "busy_tone_wav.h"
#include "device_detect.h"
#include "file_stat.h"
#include "overlay.h"
#include "overlay_image.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define HEAD 512

/* The busy tone and the short tone for a call or view the station cannot
   make now: the ones in the system image, which the station plays, and their
   copies on the data partition. */
static const char *const TONES[] = {
    "/home/bticino/ringtones/busy.wav", "/home/bticino/ringtones/diss.wav",
    "/home/bticino/cfg/extra/5/busy.wav", "/home/bticino/cfg/extra/5/diss.wav",
};
#define TONE_COUNT (sizeof(TONES) / sizeof(TONES[0]))

static int tone_path(size_t index, char *out, size_t out_len)
{
    const char *root = getenv("C300X_BUSY_TONE_ROOT");
    int written = snprintf(out, out_len, "%s%s", root != NULL ? root : "", TONES[index]);

    return written > 0 && (size_t)written < out_len;
}

static int fail(char *error, size_t error_len, const char *code)
{
    if (error != NULL && error_len > 0) {
        snprintf(error, error_len, "%s", code);
    }
    return 0;
}

/* The format of one of the station's own tones, read from its original. */
static int station_format(const char *target, unsigned *rate, unsigned *channels, int *missing)
{
    char original[C300X_OVERLAY_PATH];
    unsigned char head[HEAD];
    c300x_file_stat st;
    size_t len;
    FILE *file;

    *missing = 1;
    if (!c300x_overlay_stock_path(target, original, sizeof(original))
        || c300x_path_stat(original, &st) != 0 || !S_ISREG(st.st_mode) || (file = fopen(original, "rb")) == NULL) {
        return 0;
    }
    *missing = 0;
    len = fread(head, 1, sizeof(head), file);
    fclose(file);
    return c300x_busy_tone_format(head, len, rate, channels);
}

int c300x_busy_tone_supported(void)
{
    char path[C300X_OVERLAY_PATH];
    unsigned rate, channels;
    int missing;

    for (size_t i = 0; i < TONE_COUNT; i++) {
        if (tone_path(i, path, sizeof(path)) && station_format(path, &rate, &channels, &missing)) {
            return 1;
        }
    }
    return 0;
}

int c300x_busy_tone_soft(void)
{
    char path[C300X_OVERLAY_PATH];

    for (size_t i = 0; i < TONE_COUNT; i++) {
        if (tone_path(i, path, sizeof(path)) && c300x_overlay_kept(path)) {
            return 1;
        }
    }
    return 0;
}

/* Every station tone in a format the agent makes gets the soft tone; off gives all of them back. */
int c300x_busy_tone_set(int soft, char *error, size_t error_len)
{
    int laid = 0, all_missing = 1;

    if (!c300x_device_identity_allows_writes()) {
        return fail(error, error_len, "device_identity_mismatch");
    }
    for (size_t i = 0; i < TONE_COUNT; i++) {
        char path[C300X_OVERLAY_PATH];
        unsigned rate, channels;
        unsigned char *wav;
        size_t len;
        int missing, ok;

        if (!tone_path(i, path, sizeof(path))) {
            return fail(error, error_len, "busy_tone_path_invalid");
        }
        if (!soft) {
            if (!c300x_overlay_drop(path, error, error_len)) {
                return 0;
            }
            continue;
        }
        if (!station_format(path, &rate, &channels, &missing)) {
            all_missing = all_missing && missing;
            continue;
        }
        if ((wav = c300x_busy_tone_wav(rate, channels, &len)) == NULL) {
            return fail(error, error_len, "out_of_memory");
        }
        ok = c300x_overlay_put(path, wav, len, error, error_len);
        free(wav);
        if (!ok) {
            return 0;
        }
        laid++;
    }
    if (soft && laid == 0) {
        return fail(error, error_len, all_missing ? "busy_tone_missing" : "busy_tone_unsupported");
    }
    return 1;
}

int c300x_busy_tone_cli(int argc, char **argv)
{
    char error[48] = "";

    if (argc != 1 || (strcmp(argv[0], "status") != 0 && strcmp(argv[0], "on") != 0 && strcmp(argv[0], "off") != 0)) {
        fprintf(stderr, "usage: --busy-tone status|on|off\n");
        return 2;
    }
    if (strcmp(argv[0], "status") != 0 && !c300x_busy_tone_set(strcmp(argv[0], "on") == 0, error, sizeof(error))) {
        printf("{\"ok\":false,\"error\":\"%s\"}\n", error[0] != '\0' ? error : "busy_tone_failed");
        return 1;
    }
    printf("{\"ok\":true,\"supported\":%s,\"soft\":%s}\n",
        c300x_busy_tone_supported() ? "true" : "false", c300x_busy_tone_soft() ? "true" : "false");
    return 0;
}
