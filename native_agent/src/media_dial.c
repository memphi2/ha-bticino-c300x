#include "media_dial.h"

#include "c300x_agent.h"
#include "camera_files.h"
#include "device_profile.h"
#include "firmware_version.h"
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

/* Only the first private address is used for direct selection. A malformed
 * entrance cannot be skipped: it could be another claim to the same ID. */
static int add(struct directory *map, const char *obj, const char *end)
{
    const char *address, *values;
    char type[64];
    if (!field(obj, end, "deviceType", type, sizeof(type))) return 0;
    if (strcmp(type, "EU")) return 1;
    if (map->count == MAX_ENDPOINTS || !field(obj, end, "device", type, sizeof(type))
        || strcmp(type, "AudioVideoTerminal")
        || !field(obj, end, "system", type, sizeof(type)) || strcmp(type, "videodoorentry")
        || c300x_json_unique_member(obj, end, "privateAddress", &address) != 1
        || !field(address, end, "addressType", type, sizeof(type)) || strcmp(type, "OPEN")
        || c300x_json_unique_member(address, end, "addressValues", &values) != 1 || *values != '[')
        return 0;
    struct endpoint *entry = &map->entries[map->count];
    if (!field(space(values + 1), end, "value", entry->where, sizeof(entry->where))
        || !c300x_media_devaddr_valid(entry->where)
        || !field(obj, end, "id", entry->id, sizeof(entry->id)) || !entry->id[0]) return 0;
    for (const unsigned char *p = (const unsigned char *)entry->id; *p; ++p)
        if (*p < 0x21 || *p > 0x7e) return 0;
    ++map->count;
    return 1;
}

static int parse(struct directory *map, const char *json)
{
    const char *p, *end = json + strlen(json);
    if (!c300x_json_object_valid(json) || c300x_json_unique_member(json, end, "modules", &p) != 1
        || *p != '[') return 0;
    p = space(p + 1);
    while (*p != ']') {
        const char *after = c300x_json_skip_value(p, end);
        if (!after || !add(map, p, after)) return 0;
        p = space(after);
        if (*p == ',') p = space(p + 1);
    }
    return 1;
}

static struct directory load(void)
{
    struct directory map = {0};
    if (!c300x_device_uses_view_modules()) {
        map.numeric = 1;
        return map;
    }
    char version[C300X_MAX_VERSION_LEN];
    resolve_device_firmware(NULL, version, sizeof(version));
    if (c300x_device_profile().model_check != C300X_MODEL_CHECK_OK
        || !(c300x_device_firmware_features(version) & C300X_STATION_MODULE_VIEWS)
        || !module_mode()) return map;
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
    const struct endpoint *match = NULL;
    for (size_t i = 0; i < map->count; ++i) {
        if (!strcmp(where, map->entries[i].where)) {
            if (match) return NULL;
            match = &map->entries[i];
        }
    }
    if (!match) return NULL;
    for (size_t i = 0; i < map->count; ++i)
        if (&map->entries[i] != match && !strcmp(map->entries[i].id, match->id)) return NULL;
    return match->id;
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
