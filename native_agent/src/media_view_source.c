#include "media_view_source.h"

#include "camera_catalog.h"
#include "json_util.h"
#include "media_default_route.h"
#include "media_unit.h"
#include "outdoor_units.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* As c300x_view_for_path resolves a fixed path: the address its dialog
 * dials and whether as TVCC. */
static int same_view(const struct c300x_media_view *view, const char *target, const char *dial)
{
    char where[C300X_MEDIA_DEVADDR_LEN];
    int tvcc = c300x_media_target_decode(target, where, sizeof(where));
    return tvcc >= 0 && tvcc == view->tvcc && !strcmp(dial && dial[0] ? dial : where, view->dial);
}

/* Each fixed path that shows view counts; path keeps the first. */
static int unit_paths(const struct c300x_config *config, const struct c300x_media_view *view, char *path, size_t len,
                      int *found)
{
    struct c300x_outdoor_units *units = calloc(1, sizeof(*units));
    char seen[C300X_UNIT_PATH_LEN];
    if (!units) return 0;
    c300x_outdoor_units_load(units, C300X_ARCHIVE_XML_PATH, C300X_CONF_XML_PATH,
                             config->video_sip_devaddr, config->lock_address);
    c300x_unit_state_path(config, "outdoor-units-seen", seen, sizeof(seen));
    c300x_outdoor_units_load_seen(units, seen);
    for (int i = 0; i < units->count; ++i) {
        const char *dial = c300x_unit_stream_dial(config, units, i);
        if (dial && same_view(view, units->items[i].where, dial)
            && (*found)++ == 0 && snprintf(path, len, "/outdoor-units/%s/video", units->items[i].id) >= (int)len)
            ++*found; /* An id that does not fit names nothing. */
    }
    free(units);
    return 1;
}

static int camera_paths(const struct c300x_media_view *view, char *path, size_t len, int *found)
{
    struct c300x_camera_catalog *catalog;
    if (!c300x_camera_firmware_supported()) return 1;
    if (!(catalog = calloc(1, sizeof(*catalog)))) return 0;
    if (c300x_camera_catalog_refresh(catalog, 1)) {
        for (unsigned i = 0; i < catalog->count; ++i) {
            const struct c300x_camera_item *item = &catalog->items[i];
            if (c300x_media_devaddr_valid(item->where) && same_view(view, item->id, NULL)
                && (*found)++ == 0 && snprintf(path, len, "/cameras/%s/video", item->id) >= (int)len)
                ++*found;
        }
    }
    free(catalog);
    return 1;
}

int c300x_view_source_json(const struct c300x_config *config, const struct c300x_video_status *status,
                           char *out, size_t out_len)
{
    char path[96], escaped[2 * sizeof(path)], source[sizeof(escaped) + 2] = "null";
    if (!out || !out_len) return 0;
    snprintf(out, out_len, "null");
    if (!config || !status || !status->view_running || !config->video_enabled) return out_len >= 5;
    /* Never a guess: a view that more than one fixed path shows names none,
     * so a start of any of them takes it over. */
    int found = 0;
    if (unit_paths(config, &status->view, path, sizeof(path), &found)
        && camera_paths(&status->view, path, sizeof(path), &found) && found == 1) {
        c300x_json_escape_string(path, escaped, sizeof(escaped));
        snprintf(source, sizeof(source), "\"%s\"", escaped);
    }
    int written = snprintf(out, out_len, "{\"source\":%s,\"fixed\":%s,\"station_joins\":%s}", source,
                           status->view_fixed ? "true" : "false", status->view_station_joins ? "true" : "false");
    if (written < 0 || (size_t)written >= out_len) {
        snprintf(out, out_len, "null");
        return 0;
    }
    return 1;
}
