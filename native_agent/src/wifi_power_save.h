#ifndef C300X_WIFI_POWER_SAVE_H
#define C300X_WIFI_POWER_SAVE_H

#include "c300x_agent.h"
#include "wifi_nl80211.h"

/* With wifi.powerSave false, turns power save off at start and again whenever
 * a check finds it on, such as after the driver was loaded again. Checks run
 * at the system metrics sample interval. Returns the poll timeout in ms, -1
 * while the stock setting leaves the kernel alone. */
int c300x_wifi_power_save_tick(const struct c300x_config *config, long long now_ms);
/* Applies the current setting once, right after it changed. */
int c300x_wifi_power_save_apply(const struct c300x_config *config, struct c300x_wifi_link *link);

#endif
