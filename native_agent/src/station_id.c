#include "station_id.h"
#include "c300x_agent.h"
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* The Wi-Fi interface of every C300X and C100X firmware; its address comes
 * from the station's EEPROM (C300X wl18xx_mac) or the Wi-Fi module (C100X). */
#define STATION_INTERFACE "wlan0"

static int hex_value(char ch)
{
    if (ch >= '0' && ch <= '9') return ch - '0';
    if (ch >= 'a' && ch <= 'f') return ch - 'a' + 10;
    if (ch >= 'A' && ch <= 'F') return ch - 'A' + 10;
    return -1;
}

/* sysfs writes "aa:bb:cc:dd:ee:ff\n"; anything else is refused. */
static int parse_mac(const char *raw, unsigned char mac[6])
{
    for (int index = 0; index < 6; index++) {
        const char *pair = raw + index * 3;
        int high = hex_value(pair[0]);
        int low = high < 0 ? -1 : hex_value(pair[1]);
        if (low < 0) return 0;
        if (index < 5 ? pair[2] != ':' : (pair[2] != '\n' && pair[2] != '\0')) return 0;
        mac[index] = (unsigned char)(high << 4 | low);
    }
    return 1;
}

/* Bit 0 marks a group address, bit 1 one set locally (random or made up). */
static int globally_unique(const unsigned char mac[6])
{
    return (mac[0] & 0x03) == 0 && (mac[0] | mac[1] | mac[2] | mac[3] | mac[4] | mac[5]) != 0;
}

int c300x_station_id_create(char *out, size_t out_len)
{
    const char *root = getenv("C300X_NET_CLASS_ROOT");
    char path[PATH_MAX];
    char raw[32];
    unsigned char mac[6];
    FILE *file;
    int ok;

    if (out_len < C300X_STATION_ID_LEN) return 0;
    out[0] = '\0';
    ok = snprintf(path, sizeof(path), "%s/" STATION_INTERFACE "/address",
                  root && root[0] ? root : "/sys/class/net");
    if (ok < 0 || (size_t)ok >= sizeof(path)) return 0;
    file = fopen(path, "re");
    if (file == NULL) return 0;
    ok = fgets(raw, sizeof(raw), file) != NULL;
    fclose(file);
    if (!ok || !parse_mac(raw, mac) || !globally_unique(mac)) return 0;
    snprintf(out, out_len, "c300x-%02x%02x%02x%02x%02x%02x",
             mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
    return 1;
}
