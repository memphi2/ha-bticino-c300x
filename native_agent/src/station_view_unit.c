#include "station_view_unit.h"

#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "c300x_agent.h"
#include "media_unit.h"
#include "outdoor_units.h"
#include "station_view_state.h"

static pthread_mutex_t cache_mutex = PTHREAD_MUTEX_INITIALIZER;
static struct c300x_station_view_state cache;

void c300x_station_view_set_fallback(struct c300x_station_view_state *state, const char *fallback)
{
    if (strcmp(state->fallback, fallback) == 0) return;
    snprintf(state->fallback, sizeof(state->fallback), "%s", fallback);
    c300x_station_view_store_save(state->path, state->standard, state->units, state->fallback);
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
    struct c300x_outdoor_units *units = c300x_station_view_units(config);
    /* Without memory the answer is the configured address, asked again next time. */
    cache.valid = units != NULL;
    c300x_station_view_standard(units, configured, cache.standard, sizeof(cache.standard));
    c300x_station_view_units_key(units, cache.units, sizeof(cache.units));
    int evidence = c300x_station_view_evidence(units, cache.standard);
    free(units);
    c300x_unit_state_path(config, "station-view-fallback", cache.path, sizeof(cache.path));
    c300x_unit_state_path(config, "station-view-default-known", cache.known_path, sizeof(cache.known_path));
    cache.fallback[0] = '\0';
    cache.known = 0;
    if (cache.valid) {
        cache.known = c300x_station_view_known_load(cache.known_path, cache.standard);
        c300x_station_view_store_load(cache.path, cache.standard, cache.units, cache.fallback, sizeof(cache.fallback));
        if (cache.known || evidence) c300x_station_view_set_fallback(&cache, "");
    }
    memcpy(cache.files, files, sizeof(files));
    snprintf(cache.configured, sizeof(cache.configured), "%s", configured);
}

struct c300x_station_view_state *c300x_station_view_lock(const struct c300x_config *config, int refresh)
{
    pthread_mutex_lock(&cache_mutex);
    if (refresh) refresh_locked(config);
    return &cache;
}

void c300x_station_view_unlock(void) { pthread_mutex_unlock(&cache_mutex); }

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

