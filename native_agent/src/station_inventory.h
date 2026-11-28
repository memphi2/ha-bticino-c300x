#ifndef C300X_STATION_INVENTORY_H
#define C300X_STATION_INVENTORY_H
#include <stddef.h>

void c300x_station_inventory_get(int client_fd);
char *c300x_station_verified_text(const char *path, size_t limit, size_t *length, const char **state);
int c300x_inventory_unique_video(const char *where, const char *dial);

#endif
