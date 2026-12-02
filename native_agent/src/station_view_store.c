#include "station_view_store.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "media_unit.h"
#include "outdoor_units.h"

int c300x_station_view_store_load(const char *path, const char *default_address, const char *units,
                                  char *fallback, size_t fallback_len)
{
    const char *state = "missing";
    char stored_default[C300X_MEDIA_DEVADDR_LEN], stored[C300X_MEDIA_DEVADDR_LEN];
    char stored_units[C300X_STATION_VIEW_UNITS_LEN], extra;
    char *text;

    fallback[0] = '\0';
    if (path == NULL || path[0] == '\0') return 0;
    text = c300x_station_file_read(path, 1024, &state);
    if (text == NULL) {
        if (strcmp(state, "missing") != 0) (void)unlink(path);
        return 0;
    }
    int ok = sscanf(text, "%23s %23s %399s %c", stored_default, stored, stored_units, &extra) == 3
        && strcmp(stored_default, default_address) == 0 && strcmp(stored_units, units) == 0
        && c300x_media_devaddr_valid(stored);
    free(text);
    if (!ok) {
        (void)unlink(path);
        return 0;
    }
    snprintf(fallback, fallback_len, "%s", stored);
    return 1;
}

void c300x_station_view_store_save(const char *path, const char *default_address, const char *units,
                                   const char *fallback)
{
    if (fallback[0] == '\0') {
        if (path != NULL && path[0] != '\0') (void)unlink(path);
        return;
    }
    c300x_station_view_store_line(path, default_address, fallback, units);
}

void c300x_station_view_store_line(const char *path, const char *first, const char *second, const char *third)
{
    char temp[C300X_UNIT_PATH_LEN + 8];
    FILE *file;

    if (path == NULL || path[0] == '\0' || snprintf(temp, sizeof(temp), "%s.tmp", path) >= (int)sizeof(temp)) {
        return;
    }
    file = fopen(temp, "w");
    if (file == NULL) return;
    int ok = fprintf(file, "%s%s%s%s%s\n", first, second[0] ? " " : "", second, third[0] ? " " : "", third) > 0;
    ok = fflush(file) == 0 && fsync(fileno(file)) == 0 && ok;
    ok = fclose(file) == 0 && ok;
    if (!ok || rename(temp, path) != 0) (void)unlink(temp);
}
