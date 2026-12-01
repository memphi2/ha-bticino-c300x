#ifndef C300X_WIFI_NL80211_H
#define C300X_WIFI_NL80211_H

#include <stddef.h>

/* The station's Wi-Fi link as nl80211 reports it. Network names and
 * addresses are never read into it. */
struct c300x_wifi_link {
    int present;
    int ifindex;
    int connected;
    int has_signal;
    int signal_dbm;
    int has_tx_bitrate;
    int has_rx_bitrate;
    unsigned tx_bitrate_100kbps;
    unsigned rx_bitrate_100kbps;
    int has_frequency;
    unsigned frequency_mhz;
    /* -1 unknown, 0 off, 1 on. */
    int power_save;
};

/* These calls block for as long as the driver does: the kernel runs its
 * handlers inside send() and recvmsg(), and SO_RCVTIMEO does not bound that.
 * Only the Wi-Fi worker calls them. */
/* Interface, link facts and power save. */
int c300x_wifi_read(struct c300x_wifi_link *link);
/* Interface and power save only. */
int c300x_wifi_read_power_save(struct c300x_wifi_link *link);
/* Sets power save on the station interface and reads the result back. */
int c300x_wifi_set_power_save(int enabled, struct c300x_wifi_link *link);
/* "<prefix>connected":...,"<prefix>power_save":... with JSON null for
 * values the kernel did not give; 0 when out is too small. */
int c300x_wifi_link_json(const struct c300x_wifi_link *link, const char *prefix, char *out, size_t out_len);

#endif
