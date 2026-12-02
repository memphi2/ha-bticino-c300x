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
    c300x_station_view_store_save(state->path, state->standard, state->fallback);
}

/* The station's files, read once: an installation stays as it is, and one
 * that was changed takes an agent restart. The station writes conf.xml
 * while it boots, so the first use may come before it is there: until both
 * files were read the answer is the configured address, nothing is learned
 * and no stored fallback is used or removed, and the next use reads again. */
static void read_locked(const struct c300x_config *config)
{
    static const struct c300x_station_archive nothing;
    const char *configured = config ? config->video_sip_devaddr : "";
    const char *archive_state = "unreadable";
    struct c300x_station_archive *station;

    if (cache.valid) return;
    station = malloc(sizeof(*station));
    if (station != NULL) {
        c300x_station_archive_load(station, C300X_ARCHIVE_XML_PATH, C300X_CONF_XML_PATH, &archive_state);
    }
    memset(&cache.units, 0, sizeof(cache.units));
    c300x_outdoor_units_build(&cache.units, station ? station : &nothing, archive_state, configured,
                              config ? config->lock_address : "");
    /* Without a configuration there is no place for what is learned. */
    cache.valid = config != NULL && station != NULL && station->conf_read && strcmp(archive_state, "unreadable") != 0;
    free(station);
    c300x_station_view_standard(&cache.units, configured, cache.standard, sizeof(cache.standard));
    if (!cache.valid) return;
    c300x_unit_state_path(config, "station-view-fallback", cache.path, sizeof(cache.path));
    c300x_unit_state_path(config, "station-view-default-known", cache.known_path, sizeof(cache.known_path));
    cache.known = c300x_station_view_known_load(cache.known_path, cache.standard);
    c300x_station_view_store_load(cache.path, cache.standard, cache.fallback, sizeof(cache.fallback));
    struct c300x_outdoor_units *units = c300x_station_view_units(config, &cache.units);
    if (cache.known || c300x_station_view_evidence(units ? units : &cache.units, cache.standard)) {
        c300x_station_view_set_fallback(&cache, "");
    }
    free(units);
}

struct c300x_station_view_state *c300x_station_view_lock(const struct c300x_config *config)
{
    pthread_mutex_lock(&cache_mutex);
    if (config != NULL) read_locked(config);
    return &cache;
}

void c300x_station_view_unlock(void) { pthread_mutex_unlock(&cache_mutex); }

void c300x_station_view_default(const struct c300x_config *config, char *out, size_t out_len)
{
    pthread_mutex_lock(&cache_mutex);
    read_locked(config);
    snprintf(out, out_len, "%s", cache.standard);
    pthread_mutex_unlock(&cache_mutex);
}

void c300x_station_view_unit(const struct c300x_config *config, char *out, size_t out_len)
{
    pthread_mutex_lock(&cache_mutex);
    read_locked(config);
    snprintf(out, out_len, "%s", cache.fallback[0] ? cache.fallback : cache.standard);
    pthread_mutex_unlock(&cache_mutex);
}

int c300x_station_view_fallback(const struct c300x_config *config, char *out, size_t out_len)
{
    pthread_mutex_lock(&cache_mutex);
    read_locked(config);
    snprintf(out, out_len, "%s", cache.fallback);
    pthread_mutex_unlock(&cache_mutex);
    return out_len > 0 && out[0] != '\0';
}
