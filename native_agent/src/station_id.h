#ifndef C300X_STATION_ID_H
#define C300X_STATION_ID_H

#include <stddef.h>

/*
 * Writes the id a new station gets: "c300x-" and the twelve hex digits of
 * wlan0's MAC address. Returns 0 when wlan0 is missing or its address is not
 * a globally unique unicast one; no other interface stands in (usb0 carries
 * the same address on every station, eth0 a random one).
 */
int c300x_station_id_create(char *out, size_t out_len);

#endif
