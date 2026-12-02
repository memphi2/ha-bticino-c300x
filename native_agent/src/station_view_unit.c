#include "station_view_unit.h"

#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "c300x_agent.h"
#include "media_unit.h"
#include "outdoor_units.h"
#include "station_file_mark.h"
#include "station_view_store.h"

static pthread_mutex_t cache_mutex = PTHREAD_MUTEX_INITIALIZER;
static struct {
    int valid;
    struct c300x_station_file_mark files[2];
    char configured[C300X_MAX_ADDRESS_LEN];
    char standard[C300X_MEDIA_DEVADDR_LEN];
    char fallback[C300X_MEDIA_DEVADDR_LEN];
    char units[C300X_STATION_VIEW_UNITS_LEN]; /* archive.xml's unit addresses, "-" without one */
    char path[C300X_UNIT_PATH_LEN];
} cache;

/* Only a change is written. */
static void set_fallback_locked(const char *fallback)
{
    if (strcmp(cache.fallback, fallback) == 0) return;
    snprintf(cache.fallback, sizeof(cache.fallback), "%s", fallback);
    c300x_station_view_store_save(cache.path, cache.standard, cache.units, cache.fallback);
}

static struct c300x_outdoor_units *load_units(const struct c300x_config *config, int heard)
{
    struct c300x_outdoor_units *units = calloc(1, sizeof(*units));
    char seen[C300X_UNIT_PATH_LEN];

    if (units == NULL) return NULL;
    c300x_outdoor_units_load(units, C300X_ARCHIVE_XML_PATH, C300X_CONF_XML_PATH,
                             config ? config->video_sip_devaddr : "", config ? config->lock_address : "");
    if (heard) {
        c300x_unit_state_path(config, "outdoor-units-seen", seen, sizeof(seen));
        c300x_outdoor_units_load_seen(units, seen);
    }
    return units;
}

/* The default address of the station's files as they are now, and the
 * fallback stored for exactly that default and unit list: one learned for
 * another configuration ends. */
static void refresh_locked(const struct c300x_config *config)
{
    const char *configured = config ? config->video_sip_devaddr : "";
    struct c300x_station_file_mark files[2];

    c300x_station_file_mark(C300X_ARCHIVE_XML_PATH, &files[0]);
    c300x_station_file_mark(C300X_CONF_XML_PATH, &files[1]);
    if (cache.valid && memcmp(files, cache.files, sizeof(files)) == 0 && strcmp(configured, cache.configured) == 0) {
        return;
    }
    struct c300x_outdoor_units *units = load_units(config, 0);
    /* Without memory the answer is the configured address, asked again next time. */
    cache.valid = units != NULL;
    c300x_station_view_standard(units, configured, cache.standard, sizeof(cache.standard));
    c300x_station_view_units_key(units, cache.units, sizeof(cache.units));
    free(units);
    c300x_unit_state_path(config, "station-view-fallback", cache.path, sizeof(cache.path));
    cache.fallback[0] = '\0';
    if (cache.valid) {
        c300x_station_view_store_load(cache.path, cache.standard, cache.units, cache.fallback, sizeof(cache.fallback));
    }
    memcpy(cache.files, files, sizeof(files));
    snprintf(cache.configured, sizeof(cache.configured), "%s", configured);
}

void c300x_station_view_default(const struct c300x_config *config, char *out, size_t out_len)
{
    pthread_mutex_lock(&cache_mutex);
    refresh_locked(config);
    snprintf(out, out_len, "%s", cache.standard);
    pthread_mutex_unlock(&cache_mutex);
}

void c300x_station_view_unit(const struct c300x_config *config, char *out, size_t out_len)
{
    pthread_mutex_lock(&cache_mutex);
    refresh_locked(config);
    snprintf(out, out_len, "%s", cache.fallback[0] ? cache.fallback : cache.standard);
    pthread_mutex_unlock(&cache_mutex);
}

int c300x_station_view_fallback(const struct c300x_config *config, char *out, size_t out_len)
{
    pthread_mutex_lock(&cache_mutex);
    refresh_locked(config);
    snprintf(out, out_len, "%s", cache.fallback);
    pthread_mutex_unlock(&cache_mutex);
    return out_len > 0 && out[0] != '\0';
}

void c300x_station_view_no_answer(const struct c300x_config *config, const char *address,
                                  char silent[][C300X_MEDIA_TARGET_LEN], int count)
{
    pthread_mutex_lock(&cache_mutex);
    refresh_locked(config);
    if (cache.fallback[0] != '\0' && strcmp(address, cache.fallback) == 0) {
        set_fallback_locked("");
    } else if (cache.fallback[0] == '\0' && strcmp(address, cache.standard) == 0) {
        struct c300x_outdoor_units *units = load_units(config, 1);
        char fallback[C300X_MEDIA_DEVADDR_LEN];
        if (c300x_station_view_candidate(units, cache.standard, silent, count, fallback, sizeof(fallback))) {
            set_fallback_locked(fallback);
        }
        free(units);
    }
    pthread_mutex_unlock(&cache_mutex);
}

void c300x_station_view_answered(const char *address)
{
    pthread_mutex_lock(&cache_mutex);
    if (cache.valid && strcmp(address, cache.standard) == 0) set_fallback_locked("");
    pthread_mutex_unlock(&cache_mutex);
}
