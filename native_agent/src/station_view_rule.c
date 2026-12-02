#include "station_view_unit.h"

#include <stdio.h>
#include <string.h>

#include "media_unit.h"
#include "outdoor_units.h"

void c300x_station_view_standard(const struct c300x_outdoor_units *units, const char *configured, char *out,
                                 size_t out_len)
{
    const struct c300x_outdoor_unit *standard = units ? c300x_outdoor_units_default(units) : NULL;
    char address[C300X_UNIT_WHERE_LEN] = "";

    if (standard != NULL) {
        /* Its id is the default address with '_' for '#'. */
        snprintf(address, sizeof(address), "%s", standard->id);
        for (char *p = address; *p; p++) if (*p == '_') *p = '#';
    }
    snprintf(out, out_len, "%s", c300x_media_devaddr_valid(address) ? address
             : c300x_media_devaddr_valid(configured) ? configured : "20");
}

int c300x_station_view_candidate(const struct c300x_outdoor_units *units, const char *standard,
                                 char silent[][C300X_MEDIA_TARGET_LEN], int count, char *out, size_t out_len)
{
    char plain[C300X_UNIT_WHERE_LEN];

    c300x_unit_action_where(standard, plain, sizeof(plain));
    /* The archive's units stand before the heard ones in the list. A heard
     * unit is one a frame named that the agent did not cause: a view
     * request names the default address, which is never taken, or a unit
     * that was in the list before, so it adds none. */
    for (int pass = 0; units && pass < 2; pass++) {
        for (int index = 0; index < units->count; index++) {
            const struct c300x_outdoor_unit *unit = &units->items[index];
            int quiet = 0;
            if (strcmp(unit->source, pass == 0 ? "archive" : "seen") != 0 || !c300x_media_devaddr_valid(unit->where)
                || strcmp(unit->action_where, plain) == 0) continue;
            for (int i = 0; i < count; i++) quiet |= strcmp(silent[i], unit->where) == 0;
            if (quiet) continue;
            snprintf(out, out_len, "%s", unit->where);
            return 1;
        }
    }
    return 0;
}

void c300x_station_view_units_key(const struct c300x_outdoor_units *units, char *out, size_t out_len)
{
    size_t used = 0;

    out[0] = '\0';
    for (int index = 0; units && index < units->count && used < out_len; index++) {
        if (strcmp(units->items[index].source, "archive") != 0) continue;
        used += (size_t)snprintf(out + used, out_len - used, "%s%s", used ? "," : "", units->items[index].where);
    }
    if (used == 0) snprintf(out, out_len, "-");
}
