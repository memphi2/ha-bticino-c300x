#ifndef C300X_STATION_INVENTORY_H
#define C300X_STATION_INVENTORY_H

void c300x_station_inventory_get(int client_fd);
int c300x_inventory_unique_video(const char *where, const char *dial);
/* 1: the archive has an internal intercom unit (10052) at this address. */
int c300x_inventory_internal_intercom(const char *address);

#endif
