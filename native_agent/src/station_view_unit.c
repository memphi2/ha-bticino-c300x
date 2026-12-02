#define _LARGEFILE64_SOURCE 1
#include "station_view_unit.h"

#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "c300x_agent.h"
#include "media_unit.h"
#include "outdoor_units.h"

/* The target's old glibc has no plain stat symbol. */
#ifdef __arm__
#include <sys/syscall.h>
typedef struct stat64 file_stat;
static int path_stat(const char *path, file_stat *st) { return (int)syscall(SYS_stat64, path, st); }
#else
typedef struct stat file_stat;
static int path_stat(const char *path, file_stat *st) { return stat(path, st); }
#endif

static int listed(const struct c300x_outdoor_unit *unit)
{
    return strcmp(unit->source, "archive") == 0 && c300x_media_devaddr_valid(unit->where);
}

void c300x_station_view_pick(const struct c300x_outdoor_units *units, const char *configured, char *out,
                             size_t out_len)
{
    const char *fallback = c300x_media_devaddr_valid(configured) ? configured : "20";
    const struct c300x_outdoor_unit *standard = units ? c300x_outdoor_units_default(units) : NULL;
    const struct c300x_outdoor_unit *first = NULL, *at_configured = NULL;
    char address[C300X_UNIT_WHERE_LEN];
    int count = 0;

    for (int index = 0; units && index < units->count; index++) {
        const struct c300x_outdoor_unit *unit = &units->items[index];
        if (!listed(unit)) continue;
        if (count++ == 0) first = unit;
        if (!at_configured && (!strcmp(unit->where, fallback) || !strcmp(unit->action_where, fallback))) {
            at_configured = unit;
        }
    }
    if (standard && listed(standard)) {
        /* Its id is the default address with '_' for '#'. */
        snprintf(address, sizeof(address), "%s", standard->id);
        for (char *p = address; *p; p++) if (*p == '_') *p = '#';
        if (c300x_media_devaddr_valid(address)) {
            snprintf(out, out_len, "%s", address);
            return;
        }
    }
    snprintf(out, out_len, "%s", count == 0 || at_configured ? fallback : first->where);
}

struct file_mark {
    int found;
    long long size, seconds, nanoseconds;
    unsigned long long inode;
};

static void mark_file(const char *path, struct file_mark *mark)
{
    file_stat st;

    memset(mark, 0, sizeof(*mark));
    if (path_stat(path, &st) != 0) return;
    mark->found = 1;
    mark->size = (long long)st.st_size;
    mark->seconds = (long long)st.st_mtim.tv_sec;
    mark->nanoseconds = (long long)st.st_mtim.tv_nsec;
    mark->inode = (unsigned long long)st.st_ino;
}

static pthread_mutex_t cache_mutex = PTHREAD_MUTEX_INITIALIZER;
static struct {
    int valid;
    struct file_mark files[2];
    char configured[C300X_MAX_ADDRESS_LEN];
    char dial[C300X_MEDIA_DEVADDR_LEN];
} cache;

void c300x_station_view_unit(const struct c300x_config *config, char *out, size_t out_len)
{
    const char *configured = config ? config->video_sip_devaddr : "";
    struct file_mark files[2];

    mark_file(C300X_ARCHIVE_XML_PATH, &files[0]);
    mark_file(C300X_CONF_XML_PATH, &files[1]);
    pthread_mutex_lock(&cache_mutex);
    if (!cache.valid || memcmp(files, cache.files, sizeof(files)) != 0 || strcmp(configured, cache.configured) != 0) {
        struct c300x_outdoor_units *units = calloc(1, sizeof(*units));
        /* Without memory the answer is the configured address, asked again next time. */
        cache.valid = units != NULL;
        if (units != NULL) {
            c300x_outdoor_units_load(units, C300X_ARCHIVE_XML_PATH, C300X_CONF_XML_PATH, configured,
                                     config ? config->lock_address : "");
        }
        c300x_station_view_pick(units, configured, cache.dial, sizeof(cache.dial));
        free(units);
        memcpy(cache.files, files, sizeof(files));
        snprintf(cache.configured, sizeof(cache.configured), "%s", configured);
    }
    snprintf(out, out_len, "%s", cache.dial);
    pthread_mutex_unlock(&cache_mutex);
}
