#include "unit_media.h"

#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "file_atomic.h"
#include "string_util.h"

#define MEDIA_MAX_BYTES 1024

struct table {
    char unit[C300X_MAX_OUTDOOR_UNITS][C300X_UNIT_WHERE_LEN];
    int video[C300X_MAX_OUTDOOR_UNITS];
    int count;
};

static pthread_mutex_t learn_mutex = PTHREAD_MUTEX_INITIALIZER;

int c300x_view_targets_station(const char *own, const char *target, size_t length)
{
    return own && *own && strlen(own) == length && !memcmp(own, target, length);
}

int c300x_unit_media_frame(const char *frame, const char *own, int *video, char *where, size_t where_len)
{
    int what, kind, mode, used = 0;
    size_t length = frame != NULL ? strlen(frame) : 0;
    const char *start, *end;

    if (length < 8 || strcmp(frame + length - 2, "##") != 0
        || sscanf(frame, "*8*%d#%d#%d%n", &what, &kind, &mode, &used) != 3 || used == 0
        || (mode != 2 && mode != 4)) {
        return 0;
    }
    if (what == 9 && kind == 1 && frame[used] == '*') {
        start = frame + used + 1;
        end = frame + length - 2;
    } else if (what == 1 && kind == 5 && mode == 2 && frame[used] == '#') {
        start = frame + used + 1;
        end = strchr(start, '*');
        /* Another indoor unit's view says nothing of this station's call. */
        if (end == NULL || !c300x_view_targets_station(own, end + 1, (size_t)(frame + length - 2 - end - 1))) {
            return 0;
        }
    } else {
        return 0;
    }
    if (end == NULL || end <= start || (size_t)(end - start) >= where_len) {
        return 0;
    }
    memcpy(where, start, (size_t)(end - start));
    where[end - start] = '\0';
    *video = mode == 4;
    return c300x_unit_where_valid(where);
}

static void load(struct table *table, const char *path)
{
    const char *state = "missing";
    char *text = path != NULL && path[0] != '\0' ? c300x_station_file_read(path, MEDIA_MAX_BYTES, &state) : NULL;
    char *line = text;

    memset(table, 0, sizeof(*table));
    while (line != NULL && *line != '\0' && table->count < C300X_MAX_OUTDOOR_UNITS) {
        char *next = strchr(line, '\n');
        char unit[C300X_UNIT_WHERE_LEN];
        int video;
        if (next != NULL) {
            *next++ = '\0';
        }
        if (sscanf(line, "%23s %d", unit, &video) == 2 && (video == 0 || video == 1)) {
            c300x_copy_string(table->unit[table->count], sizeof(table->unit[0]), unit);
            table->video[table->count++] = video;
        }
        line = next;
    }
    free(text);
}

static int find(const struct table *table, const char *unit)
{
    for (int index = 0; index < table->count; index++) {
        if (strcmp(table->unit[index], unit) == 0) {
            return index;
        }
    }
    return -1;
}

int c300x_unit_media_get(const char *path, const char *unit)
{
    struct table table;
    load(&table, path);
    int index = unit != NULL ? find(&table, unit) : -1;
    return index >= 0 ? table.video[index] : -1;
}

static int save(const struct table *table, const char *path)
{
    char temp[C300X_ATOMIC_TEMP_LEN];
    FILE *file = c300x_atomic_open(path, temp, sizeof(temp));
    int ok = file != NULL;

    for (int index = 0; ok && index < table->count; index++) {
        ok = fprintf(file, "%s %d\n", table->unit[index], table->video[index]) >= 0;
    }
    return file != NULL && c300x_atomic_close(file, temp, path, ok, C300X_ATOMIC_KEEP_MODE, 0);
}

static int learn(const char *path, const char *unit, int video, int unknown_only)
{
    struct table table;
    int changed = 0;

    if (path == NULL || path[0] == '\0' || unit == NULL || unit[0] == '\0'
        || strlen(unit) >= C300X_UNIT_WHERE_LEN || (video != 0 && video != 1)) {
        return 0;
    }
    pthread_mutex_lock(&learn_mutex);
    load(&table, path);
    int index = find(&table, unit);
    if (index < 0 && table.count < C300X_MAX_OUTDOOR_UNITS) {
        index = table.count++;
        c300x_copy_string(table.unit[index], sizeof(table.unit[0]), unit);
        table.video[index] = -1;
    }
    if (index >= 0 && table.video[index] != video && (!unknown_only || table.video[index] < 0)) {
        table.video[index] = video;
        changed = save(&table, path);
    }
    pthread_mutex_unlock(&learn_mutex);
    return changed;
}

int c300x_unit_media_learn(const char *path, const char *unit, int video)
{
    return learn(path, unit, video, 0);
}

int c300x_unit_media_learn_ring_audio(const char *path, const char *unit)
{
    return learn(path, unit, 0, 1);
}

void c300x_unit_media_apply(struct c300x_outdoor_units *units, const char *path)
{
    struct table table;
    load(&table, path);
    for (int index = 0; index < units->count; index++) {
        int found = find(&table, units->items[index].id);
        units->items[index].video = found >= 0 ? table.video[found] : -1;
    }
}

const char *c300x_unit_media_json(int video)
{
    return video == 1 ? "true" : video == 0 ? "false" : "null";
}
