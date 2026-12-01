#ifndef C300X_WIFI_WORKER_H
#define C300X_WIFI_WORKER_H

#include "c300x_agent.h"
#include "wifi_nl80211.h"

/* Every nl80211 exchange runs on one worker thread, one job at a time. The
 * kernel runs the driver's handlers inside send() and recvmsg(), and a
 * driver waiting on a wedged chip holds them up to its own timeout; the
 * main loop only takes the last finished reading and queues work. */

/* The last finished reading; present 0 and power_save -1 before the first. */
void c300x_wifi_snapshot(struct c300x_wifi_link *link);
/* Queues a fresh reading. */
void c300x_wifi_request_read(void);
/* Queues one power save write (1 on, 0 off), followed by a reading.
 * Returns 0 when the worker thread could not be started; the write then
 * waits for the next request that starts it. */
int c300x_wifi_request_power_save(int enabled);
/* With wifi.powerSave false, queues a check at the system metrics sample
 * interval that turns power save off again whenever it finds it on, the
 * first one right at start. Returns the poll timeout in ms, -1 while the
 * stock setting leaves the kernel alone. */
int c300x_wifi_power_save_tick(const struct c300x_config *config, long long now_ms);

#endif
