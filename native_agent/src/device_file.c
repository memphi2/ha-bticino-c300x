#ifdef __arm__
#ifndef _LARGEFILE64_SOURCE
#define _LARGEFILE64_SOURCE 1
#endif
#endif

#include "device_file.h"

#include "c300x_agent.h"
#include "file_atomic.h"
#include "file_stat.h"

#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

int c300x_device_file_read(const char *path, char **data, size_t *len, mode_t *mode) {
    c300x_file_stat st;
    FILE *fp;
    char *buffer;
    size_t got;

    if (c300x_path_stat(path, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size < 0
        || (size_t)st.st_size > C300X_DEVICE_FILE_MAX) {
        return 0;
    }
    fp = fopen(path, "rb");
    if (fp == NULL) {
        return 0;
    }
    buffer = malloc((size_t)st.st_size + 1);
    if (buffer == NULL) {
        fclose(fp);
        return 0;
    }
    got = fread(buffer, 1, (size_t)st.st_size, fp);
    fclose(fp);
    if (got != (size_t)st.st_size) {
        free(buffer);
        return 0;
    }
    buffer[got] = '\0';
    *data = buffer;
    *len = got;
    if (mode != NULL) {
        *mode = (mode_t)(st.st_mode & 07777);
    }
    return 1;
}

/* Write data to path atomically: write a sibling temp file, fsync it, then
 * rename it over the target. A mid-write failure (short fwrite, fsync error,
 * full partition, power loss) therefore leaves the ORIGINAL file intact instead
 * of a truncated/corrupt live config. When the target already exists we copy its
 * owner+mode onto the temp first (the rename gives a new inode); a new target
 * gets 0600 on the temp, so nothing is chmodded by name after the rename. */
int c300x_device_file_write(const char *path, const char *data, size_t len) {
    c300x_file_stat st;
    int have_meta = c300x_path_stat(path, &st) == 0 && S_ISREG(st.st_mode);
    char tmp[C300X_ATOMIC_TEMP_LEN];
    FILE *fp = c300x_atomic_open_private(path, tmp, sizeof(tmp));
    int ok;

    if (fp == NULL) {
        return 0;
    }
    ok = fwrite(data, 1, len, fp) == len && (!have_meta || fchown(fileno(fp), st.st_uid, st.st_gid) == 0);
    return c300x_atomic_close(fp, tmp, path, ok, have_meta ? (int)(st.st_mode & 07777) : 0600, 0);
}
