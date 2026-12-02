#ifndef C300X_STATION_VIEW_STORE_H
#define C300X_STATION_VIEW_STORE_H

#include <stddef.h>

/* The station path's learned fallback unit, kept across agent restarts in
 * station-view-fallback next to the agent's configuration, like the heard
 * units (outdoor-units-seen): one line "<default> <fallback>", the default
 * address it stands in for. Written only when the fallback changes, never
 * per start. */

/* The stored fallback for default_address; a file for another default
 * address, or with any other content, is removed and counts as none. */
int c300x_station_view_store_load(const char *path, const char *default_address, char *fallback,
                                  size_t fallback_len);
/* Stores fallback; an empty one removes the file. */
void c300x_station_view_store_save(const char *path, const char *default_address, const char *fallback);
/* Writes "<first>[ <second>]" as the file's one line, through a temporary
 * file. */
void c300x_station_view_store_line(const char *path, const char *first, const char *second);

#endif
