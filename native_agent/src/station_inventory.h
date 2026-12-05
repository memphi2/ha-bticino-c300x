#ifndef C300X_STATION_INVENTORY_H
#define C300X_STATION_INVENTORY_H

void c300x_station_inventory_get(int client_fd);
int c300x_inventory_unique_video(const char *where, const char *dial);
/* The call kind of the intercom unit the archive lists at exactly this
 * address: 6 internal (10052), 7 external (10053), 0 none, -1 both. */
int c300x_inventory_intercom_kind(const char *address);
/* 1: the archive has an item of this inventory type (general_intercom, pager). */
int c300x_inventory_has(const char *type);

#endif
