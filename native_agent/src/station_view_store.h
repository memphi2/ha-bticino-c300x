#ifndef C300X_STATION_VIEW_STORE_H
#define C300X_STATION_VIEW_STORE_H

#include <stddef.h>

/* The station path's learned fallback unit, kept across agent restarts in
 * station-view-fallback next to the agent's configuration, like the heard
 * units (outdoor-units-seen): one line "<default> <fallback> <units>", the
 * default address and archive.xml's unit addresses it was learned against.
 * Written only when the fallback changes, never per start. */
#define C300X_STATION_VIEW_UNITS_LEN 400

/* The stored fallback when it was learned against default_address and
 * units; a file learned against anything else, or unreadable, is removed. */
int c300x_station_view_store_load(const char *path, const char *default_address, const char *units,
                                  char *fallback, size_t fallback_len);
/* Stores fallback; an empty one removes the file. */
void c300x_station_view_store_save(const char *path, const char *default_address, const char *units,
                                   const char *fallback);
/* Writes "<first>[ <second>][ <third>]" as the file's one line, through a
 * temporary file. */
void c300x_station_view_store_line(const char *path, const char *first, const char *second, const char *third);

#endif
