#ifdef __arm__
#ifndef _LARGEFILE64_SOURCE
#define _LARGEFILE64_SOURCE 1
#endif
#endif

#include "overlay_image.h"

#include "busy_tone_wav.h"
#include "file_atomic.h"
#include "file_stat.h"
#include "overlay_delta.h"
#include "overlay_mount.h"
#include "overlay_store.h"
#include "sha256.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define MAGIC "c300x-overlay 2"
#define MAX_RECORDS 4096
#define MAX_IMAGE (64u << 20)

void c300x_overlay_image_init(struct c300x_overlay_image *image, const char *target, int tree)
{
    memset(image, 0, sizeof(*image));
    image->tree = tree;
    if (target != NULL) {
        snprintf(image->target, sizeof(image->target), "%s", target);
    }
}

struct c300x_overlay_record *c300x_overlay_image_add(struct c300x_overlay_image *image)
{
    struct c300x_overlay_record *grown;

    if (image->count >= MAX_RECORDS) {
        return NULL;
    }
    grown = realloc(image->records, (image->count + 1) * sizeof(*grown));
    if (grown == NULL) {
        return NULL;
    }
    image->records = grown;
    memset(&grown[image->count], 0, sizeof(*grown));
    return &grown[image->count++];
}

void c300x_overlay_image_free(struct c300x_overlay_image *image)
{
    for (size_t i = 0; i < image->count; i++) {
        free(image->records[i].owned);
        free(image->records[i].original_owned);
    }
    free(image->records);
    free(image->buffer);
    memset(image, 0, sizeof(*image));
}

int c300x_overlay_read(const char *path, unsigned char **data, size_t *len)
{
    c300x_file_stat st;
    FILE *file;
    int ok;

    *data = NULL;
    *len = 0;
    if (c300x_path_stat(path, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size < 0
        || (unsigned long long)st.st_size > MAX_IMAGE || (file = fopen(path, "rbe")) == NULL) {
        return 0;
    }
    *data = malloc((size_t)st.st_size + 1);
    ok = *data != NULL && fread(*data, 1, (size_t)st.st_size, file) == (size_t)st.st_size;
    fclose(file);
    if (!ok) {
        free(*data);
        *data = NULL;
        return 0;
    }
    (*data)[st.st_size] = '\0';
    *len = (size_t)st.st_size;
    return 1;
}

/* The station's original of one record, NULL when it has none. */
static int stock_path(const struct c300x_overlay_image *image, const struct c300x_overlay_record *record,
    char *out, size_t out_len)
{
    char base[C300X_OVERLAY_PATH];

    if (image->originals != NULL) {
        snprintf(base, sizeof(base), "%s", image->originals);
    } else if (!c300x_overlay_mount_stock(image->target, base, sizeof(base))) {
        return 0;
    }
    return (strcmp(record->name, ".") == 0 ? snprintf(out, out_len, "%s", base)
            : snprintf(out, out_len, "%s/%s", base, record->name)) < (int)out_len;
}

/* The original of a record read from the station, if it is the one named. */
static unsigned char *read_original(const struct c300x_overlay_image *image,
    const struct c300x_overlay_record *record, size_t *len)
{
    char path[C300X_OVERLAY_PATH], sha[65];
    unsigned char *data;

    if (!stock_path(image, record, path, sizeof(path)) || !c300x_overlay_read(path, &data, len)) {
        return NULL;
    }
    if (!c300x_sha256_bytes_hex(data, *len, sha, sizeof(sha)) || strcmp(sha, record->stock) != 0) {
        free(data);
        return NULL;
    }
    return data;
}

/* The agent's own file of the record's name, if it has the record's content. */
static unsigned char *read_own(const struct c300x_overlay_record *record)
{
    char path[C300X_OVERLAY_PATH], sha[65];
    unsigned char *data;
    size_t len;

    if (!c300x_overlay_own_path(record->name, path, sizeof(path)) || !c300x_overlay_read(path, &data, &len)) {
        return NULL;
    }
    if (len != record->len || !c300x_sha256_bytes_hex(data, len, sha, sizeof(sha)) || strcmp(sha, record->sha) != 0) {
        free(data);
        return NULL;
    }
    return data;
}

/* 'D': the changes to the station's original. 'T': the agent's soft tone in
 * the format of the station's tone, made again from the original, nothing of
 * it is kept. 'A': a file the station has not is the agent's own file of that
 * name, nothing of it is kept. 'F': no content. */
static int write_record(FILE *file, const struct c300x_overlay_image *image, const struct c300x_overlay_record *record)
{
    const unsigned char *original = record->original;
    unsigned char *read = NULL, *edit = NULL, *tone = NULL;
    size_t original_len = record->original_len, edit_len = 0, tone_len = 0;
    char kind = 'F';
    int ok = 1;

    if (strcmp(record->sha, "-") != 0 && record->len > 0 && strcmp(record->stock, "-") == 0) {
        kind = 'A';
        ok = (read = read_own(record)) != NULL;
        if (!ok) {
            fprintf(stderr, "overlay: %s is no file of the agent\n", record->name);
        }
    } else if (strcmp(record->sha, "-") != 0 && record->len > 0) {
        kind = 'D';
        if (original == NULL) {
            original = read = read_original(image, record, &original_len);
        }
        if (original != NULL && (tone = c300x_busy_tone_like(original, original_len, &tone_len)) != NULL
            && tone_len == record->len && memcmp(tone, record->data, tone_len) == 0) {
            kind = 'T';
        } else {
            ok = original != NULL
                && c300x_overlay_delta_make(original, original_len, record->data, record->len, &edit, &edit_len);
        }
    }
    ok = ok && fprintf(file, "%s %s %o %zu %c %zu %s\n", record->stock, record->sha, record->mode, record->len, kind,
                       edit_len, record->name) > 0
        && (edit_len == 0 || fwrite(edit, 1, edit_len, file) == edit_len);
    free(read);
    free(edit);
    free(tone);
    return ok;
}

int c300x_overlay_image_save(const char *path, const struct c300x_overlay_image *image)
{
    char temp[C300X_ATOMIC_TEMP_LEN];
    /* The data partition is mounted sync: few large writes. glibc takes no
     * size from setvbuf without a buffer of the caller's. */
    unsigned char *buffer = malloc(1 << 16);
    FILE *file = buffer != NULL ? c300x_atomic_open(path, temp, sizeof(temp)) : NULL;
    int ok;

    if (file == NULL) {
        free(buffer);
        return 0;
    }
    ok = setvbuf(file, (char *)buffer, _IOFBF, 1 << 16) == 0
        && fprintf(file, MAGIC "\n%s\n%s\n%zu\n", image->target, image->tree ? "tree" : "file", image->count) > 0;
    for (size_t i = 0; ok && i < image->count; i++) {
        ok = write_record(file, image, &image->records[i]);
    }
    ok = c300x_atomic_close(file, temp, path, ok, C300X_ATOMIC_KEEP_MODE, 0);
    free(buffer);
    return ok;
}

/* The next line, cut at its newline; NULL at the end. */
static char *next_line(unsigned char *buffer, size_t len, size_t *at)
{
    char *line = (char *)buffer + *at;
    char *end = *at < len ? memchr(line, '\n', len - *at) : NULL;

    if (end == NULL) {
        return NULL;
    }
    *end = '\0';
    *at += (size_t)(end - line) + 1;
    return line;
}

static int safe_name(const char *name, int tree)
{
    size_t len = strlen(name);

    if (!tree) {
        return strcmp(name, ".") == 0;
    }
    return len > 0 && name[0] != '/' && strncmp(name, "../", 3) != 0 && strstr(name, "/../") == NULL
        && strcmp(name, ".") != 0 && strcmp(name, "..") != 0
        && (len < 3 || strcmp(name + len - 3, "/..") != 0);
}

/* Built from the original or the agent's own file: NULL data when the station
 * or the agent has another one. */
static int build_record(const struct c300x_overlay_image *image, struct c300x_overlay_record *record, char kind,
    const unsigned char *edit, size_t edit_len)
{
    unsigned char *original;
    size_t original_len;
    int ok;

    if (kind == 'A') {
        record->owned = read_own(record);
        record->data = record->owned;
        return 1;
    }
    if ((original = read_original(image, record, &original_len)) == NULL) {
        return 1;
    }
    if (kind == 'T') {
        size_t tone_len = 0;
        record->owned = c300x_busy_tone_like(original, original_len, &tone_len);
        free(original);
        if (record->owned != NULL && tone_len != record->len) {
            free(record->owned);
            record->owned = NULL;
        }
        record->data = record->owned;
        return 1;
    }
    ok = c300x_overlay_delta_apply(original, original_len, edit, edit_len, record->len, &record->owned);
    free(original);
    record->data = record->owned;
    return ok;
}

static int load_record(struct c300x_overlay_image *image, size_t size, size_t *at, int build)
{
    char *line = next_line(image->buffer, size, at);
    struct c300x_overlay_record *record = c300x_overlay_image_add(image);
    const unsigned char *payload;
    char sha[65], kind = 0;
    size_t payload_len = 0;
    int name_at = 0;

    if (line == NULL || record == NULL
        || sscanf(line, "%64s %64s %o %zu %c %zu %n", record->stock, record->sha, &record->mode, &record->len, &kind,
                  &payload_len, &name_at) != 6
        || name_at == 0 || strlen(line + name_at) >= sizeof(record->name) || payload_len > size - *at
        || (kind != 'F' && kind != 'D' && kind != 'T' && kind != 'A')
        || (kind == 'F' && (payload_len != 0 || record->len != 0))
        || (kind == 'A' && (payload_len != 0 || strcmp(record->stock, "-") != 0))
        || (kind == 'T' && (payload_len != 0 || strcmp(record->stock, "-") == 0))
        || (kind == 'D' && strcmp(record->stock, "-") == 0)) {
        return 0;
    }
    snprintf(record->name, sizeof(record->name), "%s", line + name_at);
    payload = image->buffer + *at;
    *at += payload_len;
    if (!safe_name(record->name, image->tree)) {
        return 0;
    }
    if (strcmp(record->sha, "-") == 0) {
        return image->tree && record->len == 0;
    }
    if (!build) {
        return 1;
    }
    if (kind == 'F') {
        record->data = payload;
    } else if (!build_record(image, record, kind, payload, payload_len)) {
        return 0;
    }
    return record->data == NULL
        || (c300x_sha256_bytes_hex(record->data, record->len, sha, sizeof(sha)) && strcmp(sha, record->sha) == 0);
}

int c300x_overlay_image_built(const struct c300x_overlay_image *image)
{
    for (size_t i = 0; i < image->count; i++) {
        if (image->records[i].data == NULL && strcmp(image->records[i].sha, "-") != 0) {
            return 0;
        }
    }
    return 1;
}

int c300x_overlay_image_load(const char *path, struct c300x_overlay_image *image, int build)
{
    return c300x_overlay_image_load_from(path, NULL, image, build);
}

int c300x_overlay_image_load_from(const char *path, const char *originals, struct c300x_overlay_image *image,
    int build)
{
    size_t size = 0, at = 0;
    unsigned long count = 0;
    const char *line;

    c300x_overlay_image_init(image, NULL, 0);
    image->originals = originals;
    if (!c300x_overlay_read(path, &image->buffer, &size)) {
        return 0;
    }
    if ((line = next_line(image->buffer, size, &at)) == NULL || strcmp(line, MAGIC) != 0
        || (line = next_line(image->buffer, size, &at)) == NULL || line[0] != '/'
        || strlen(line) >= sizeof(image->target)) {
        goto broken;
    }
    snprintf(image->target, sizeof(image->target), "%s", line);
    if ((line = next_line(image->buffer, size, &at)) == NULL
        || (strcmp(line, "tree") != 0 && strcmp(line, "file") != 0)) {
        goto broken;
    }
    image->tree = strcmp(line, "tree") == 0;
    if ((line = next_line(image->buffer, size, &at)) == NULL || sscanf(line, "%lu", &count) != 1
        || count == 0 || count > MAX_RECORDS || (!image->tree && count != 1)) {
        goto broken;
    }
    while (image->count < count) {
        if (!load_record(image, size, &at, build)) {
            goto broken;
        }
    }
    if (at == size) {
        return 1;
    }
broken:
    c300x_overlay_image_free(image);
    return 0;
}
