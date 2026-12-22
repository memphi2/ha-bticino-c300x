#ifndef C300X_OVERLAY_GUARD_H
#define C300X_OVERLAY_GUARD_H

/* Clears the boot guard's count once the station's display program has run
 * without a restart for a while: the patched station is up then. Runs beside
 * the agent and ends by itself. */
void c300x_overlay_guard_start(void);

/* One look: pid of the display program now (0: none) at a time in ms.
 * Returns 1 when the same one has run long enough. */
#define C300X_OVERLAY_READY_MS 180000
struct c300x_overlay_watch {
    long pid;
    long long since_ms;
};
int c300x_overlay_watch_step(struct c300x_overlay_watch *watch, long pid, long long now_ms);

#endif
