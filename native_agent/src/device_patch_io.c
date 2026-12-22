#ifdef __arm__
#ifndef _LARGEFILE64_SOURCE
#define _LARGEFILE64_SOURCE 1
#endif
#endif

#define _POSIX_C_SOURCE 200809L

#include "device_patch_io.h"

#include "c300x_agent.h"
#include "sha256.h"
#include "string_util.h"
#include "file_stat.h"

#include <errno.h>
#include <stdio.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

int c300x_patch_file_size_matches(const char *path, size_t size)
{
    c300x_file_stat st;
    return c300x_path_stat(path, &st) == 0 && S_ISREG(st.st_mode)
        && st.st_size >= 0 && (uintmax_t)st.st_size == (uintmax_t)size;
}

int c300x_patch_ensure_parent_dir(const char *path)
{
    char buffer[C300X_MAX_PATH_LEN];
    char *slash;

    if (strlen(path) >= sizeof(buffer)) {
        return 0;
    }
    c300x_copy_string(buffer, sizeof(buffer), path);
    slash = strrchr(buffer, '/');
    if (slash == NULL) {
        return 1;
    }
    *slash = '\0';
    for (char *p = buffer + 1; *p != '\0'; p++) {
        if (*p == '/') {
            *p = '\0';
            if (mkdir(buffer, 0755) != 0 && errno != EEXIST) {
                return 0;
            }
            *p = '/';
        }
    }
    return mkdir(buffer, 0755) == 0 || errno == EEXIST;
}

int c300x_patch_read_file(const char *path, unsigned char **data, size_t *len)
{
    c300x_file_stat st;
    FILE *fp;
    size_t read_len;

    *data = NULL;
    *len = 0;
    if (c300x_path_stat(path, &st) != 0 || st.st_size <= 0) {
        return 0;
    }
    *data = malloc((size_t)st.st_size);
    if (*data == NULL) {
        return 0;
    }
    fp = fopen(path, "rb");
    if (fp == NULL) {
        free(*data);
        *data = NULL;
        return 0;
    }
    read_len = fread(*data, 1, (size_t)st.st_size, fp);
    if (ferror(fp) || read_len != (size_t)st.st_size) {
        fclose(fp);
        free(*data);
        *data = NULL;
        return 0;
    }
    fclose(fp);
    *len = read_len;
    return 1;
}

int c300x_patch_range_matches(
    const unsigned char *data,
    size_t len,
    const struct c300x_patch_range *patch,
    const char *expected_sha256
)
{
    char digest[65];

    if (patch->offset + patch->range_len > len) {
        return 0;
    }
    if (!c300x_sha256_bytes_hex(data + patch->offset, patch->range_len, digest, sizeof(digest))) {
        return 0;
    }
    return strcmp(digest, expected_sha256) == 0;
}
