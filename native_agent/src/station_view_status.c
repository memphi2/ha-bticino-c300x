#include "station_view_unit.h"

#include "json_util.h"
#include "media_unit.h"
#include "string_util.h"

int c300x_station_view_json(const struct c300x_config *config, char *out, size_t out_len, size_t *used)
{
    char standard[C300X_MEDIA_DEVADDR_LEN], target[C300X_MEDIA_TARGET_LEN], where[C300X_MEDIA_DEVADDR_LEN];
    char fallback[C300X_MEDIA_DEVADDR_LEN];
    char dial[C300X_JSON_QUOTED_LEN(C300X_MEDIA_DEVADDR_LEN)], first[C300X_JSON_QUOTED_LEN(C300X_MEDIA_DEVADDR_LEN)];
    char second[C300X_JSON_QUOTED_LEN(C300X_MEDIA_DEVADDR_LEN)];

    /* What the next start dials: the session's unit while one runs. */
    c300x_station_view_unit(config, standard, sizeof(standard));
    c300x_media_unit_station(standard, target, sizeof(target));
    if (c300x_media_target_decode(target, where, sizeof(where)) < 0) where[0] = '\0';
    c300x_station_view_default(config, standard, sizeof(standard));
    (void)c300x_station_view_fallback(config, fallback, sizeof(fallback));
    return c300x_appendf(out, out_len, used, "\"station_dial\":%s,\"station_default\":%s,\"station_fallback\":%s",
                         c300x_json_string_or_null(where, dial, sizeof(dial)),
                         c300x_json_string(standard, first, sizeof(first)),
                         c300x_json_string_or_null(fallback, second, sizeof(second)));
}
