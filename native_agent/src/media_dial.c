#include "media_dial.h"

#include "c300x_agent.h"
#include "camera_files.h"
#include "device_profile.h"
#include "json_parse.h"
#include "media_default_route.h"
#include "media_unit.h"
#include "station_view_unit.h"

#include <stdlib.h>
#include <string.h>

#ifndef C300X_VIEW_MODULES_PATH
#define C300X_VIEW_MODULES_PATH "/home/bticino/cfg/extra/.bt_eliot/mymodules"
#endif
#define MAX_ENDPOINTS 128

struct endpoint {
    char where[C300X_MEDIA_DEVADDR_LEN];
    char id[C300X_MEDIA_DIAL_LEN];
};

struct directory {
    int numeric;
    size_t count;
    struct endpoint *entries;
};

/* Station settings, not the presence of a possibly stale directory, select the mode. */
static int module_mode(void)
{
    char *text = c300x_camera_file_text(c300x_camera_settings_path());
    if (!text) return 0;
    char *save = NULL;
    int inside = 0, found = 0, enabled = 0;
    for (char *line = strtok_r(text, "\r\n", &save); line; line = strtok_r(NULL, "\r\n", &save)) {
        if (*line == '[') inside = !strcmp(line, "[Working mode]");
        if (inside && !strncmp(line, "Cloud=", 6)) {
            ++found;
            enabled = !strcmp(line + 6, "eliot");
        }
    }
    free(text);
    return found == 1 && enabled;
}

static int field(const char *obj, const char *end, const char *key, char *out, size_t size)
{
    const char *value;
    return c300x_json_unique_member(obj, end, key, &value) == 1
        && c300x_json_decode_string(value, end, out, size, NULL);
}

static const char *space(const char *p)
{
    return p + strspn(p, " \t\r\n");
}

/* An entrance needs an ID and an address, the first one listed. One without
 * them is skipped: it must not cost the other entrances their view. */
static void add(struct directory *map, const char *obj, const char *end)
{
    const char *address, *values;
    char type[64];
    if (map->count == MAX_ENDPOINTS || !field(obj, end, "deviceType", type, sizeof(type)) || strcmp(type, "EU")
        || c300x_json_unique_member(obj, end, "privateAddress", &address) != 1
        || c300x_json_unique_member(address, end, "addressValues", &values) != 1 || *values != '[') return;
    struct endpoint *entry = &map->entries[map->count];
    if (!field(space(values + 1), end, "value", entry->where, sizeof(entry->where))
        || !c300x_media_devaddr_valid(entry->where)
        || !field(obj, end, "id", entry->id, sizeof(entry->id)) || !entry->id[0]) return;
    for (const unsigned char *p = (const unsigned char *)entry->id; *p; ++p)
        if (*p < 0x21 || *p > 0x7e) return;
    ++map->count;
}

static int parse(struct directory *map, const char *json)
{
    const char *p, *end = json + strlen(json);
    if (!c300x_json_object_valid(json) || c300x_json_unique_member(json, end, "modules", &p) != 1
        || *p != '[') return 0;
    p = space(p + 1);
    while (*p != ']') {
        const char *after = c300x_json_skip_value(p, end);
        if (!after) return 0;
        add(map, p, after);
        p = space(after);
        if (*p == ',') p = space(p + 1);
    }
    return 1;
}

static struct directory load(void)
{
    struct directory map = {0};
    if (c300x_device_model() != C300X_DEVICE_MODEL_C100X || !module_mode()) {
        map.numeric = 1;
        return map;
    }
    char *json = c300x_camera_file_text(C300X_VIEW_MODULES_PATH);
    if (json) {
        map.entries = calloc(MAX_ENDPOINTS, sizeof(*map.entries));
        if (map.entries && !parse(&map, json)) map.count = 0;
        free(json);
    }
    return map;
}

static const char *lookup(const struct directory *map, const char *where)
{
    if (map->numeric) return where;
    for (size_t i = 0; i < map->count; ++i) {
        if (strcmp(where, map->entries[i].where)) continue;
        /* An ID that also names another address could open the wrong entrance. */
        size_t other = 0;
        while (other < map->count && (strcmp(map->entries[other].id, map->entries[i].id)
                                      || !strcmp(map->entries[other].where, where))) ++other;
        if (other == map->count) return map->entries[i].id;
    }
    return NULL;
}

int c300x_media_dial_address(const char *where, char out[C300X_MEDIA_DIAL_LEN])
{
    struct directory map = load();
    const char *id = lookup(&map, where);
    int ok = id && strlen(id) < C300X_MEDIA_DIAL_LEN;
    if (ok) strcpy(out, id);
    free(map.entries);
    return ok;
}

void c300x_media_dial_views(const struct c300x_config *config, const struct c300x_outdoor_units *units,
                            unsigned *station, unsigned *fixed)
{
    struct directory map = load();
    char standard[C300X_MEDIA_DEVADDR_LEN];
    c300x_station_view_standard(units, config->video_sip_devaddr, standard, sizeof(standard));
    *station = *fixed = 0;
    for (int i = 0; i < units->count; ++i) {
        const char *where = i == units->default_index ? standard : units->items[i].where;
        const char *dial = c300x_unit_stream_dial(config, units, i);
        if (lookup(&map, where)) *station |= 1u << i;
        if (dial && lookup(&map, dial)) *fixed |= 1u << i;
    }
    free(map.entries);
}
