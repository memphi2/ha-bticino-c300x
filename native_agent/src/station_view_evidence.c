#include "station_view_unit.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "c300x_agent.h"
#include "outdoor_units.h"
#include "station_archive.h"
#include "station_view_store.h"

struct c300x_outdoor_units *c300x_station_view_units(const struct c300x_config *config)
{
    struct c300x_outdoor_units *units = calloc(1, sizeof(*units));
    char seen[C300X_UNIT_PATH_LEN];

    if (units == NULL) return NULL;
    c300x_outdoor_units_load(units, C300X_ARCHIVE_XML_PATH, C300X_CONF_XML_PATH,
                             config ? config->video_sip_devaddr : "", config ? config->lock_address : "");
    c300x_unit_state_path(config, "outdoor-units-seen", seen, sizeof(seen));
    c300x_outdoor_units_load_seen(units, seen);
    return units;
}

int c300x_station_view_evidence(const struct c300x_outdoor_units *units, const char *standard)
{
    char plain[C300X_UNIT_WHERE_LEN];

    c300x_unit_action_where(standard, plain, sizeof(plain));
    for (int index = 0; units && index < units->count; index++) {
        const struct c300x_outdoor_unit *unit = &units->items[index];
        /* Listed, or heard: the unit without an archive entry has the
         * qualifier only a frame of its own gave it. */
        if (strcmp(unit->action_where, plain) == 0
            && (strcmp(unit->source, "default") != 0 || strcmp(unit->where, unit->action_where) != 0)) {
            return 1;
        }
    }
    return 0;
}

int c300x_station_view_caller(const char *frame, char *where, size_t len)
{
    int mode, consumed = 0;
    size_t length = frame ? strlen(frame) : 0;

    /* *8*9#1#<mode>*<where>##: that unit rings. */
    if (length < 2 || strcmp(frame + length - 2, "##") != 0
        || sscanf(frame, "*8*9#1#%d*%n", &mode, &consumed) != 1 || consumed == 0
        || length - 2 - (size_t)consumed >= len) {
        return 0;
    }
    snprintf(where, len, "%.*s", (int)(length - 2 - (size_t)consumed), frame + consumed);
    return c300x_unit_where_valid(where);
}

int c300x_station_view_known_load(const char *path, const char *address)
{
    const char *state = "missing";
    char *text = path && path[0] ? c300x_station_file_read(path, 64, &state) : NULL;
    size_t length = strlen(address);
    /* The read drops the line's end. */
    int known = text != NULL && strncmp(text, address, length) == 0 && strspn(text + length, "\n") == strlen(text + length);

    free(text);
    return known;
}

void c300x_station_view_known_save(const char *path, const char *address)
{
    c300x_station_view_store_line(path, address, "", "");
}
