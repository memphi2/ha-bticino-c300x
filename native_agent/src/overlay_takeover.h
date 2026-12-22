#ifndef C300X_OVERLAY_TAKEOVER_H
#define C300X_OVERLAY_TAKEOVER_H

/* The patches an agent up to 3.7.0 wrote into the root are taken over only
 * before the station's own programs start: a file they have open cannot be
 * replaced without leaving the root writable until the next start. After an
 * update the agent starts the station again once, so the takeover runs. */

/* A program of the station runs: the agent started again, not the station. */
int c300x_overlay_station_running(void);

/* Patches of an earlier agent are still in the root. */
int c300x_overlay_takeover_pending(void);

/* The takeover is done: a later one may start the station again. */
void c300x_overlay_takeover_done(void);

/* 1 at most once per takeover, when the patches of an earlier agent wait for
 * a start of the station: the caller starts it now. The mark it leaves keeps
 * a takeover that fails at that start from starting the station again. */
int c300x_overlay_takeover_reboot_claim(void);

#endif
