#ifndef C300X_OVERLAY_TRIAL_H
#define C300X_OVERLAY_TRIAL_H

#include <stddef.h>

/* A patch for the next boot, on trial: for a display program that cannot be
 * restarted. Nothing changes under the running program. The boot that lays
 * the patch over has to confirm it; any later boot that finds it unconfirmed
 * puts the patch from before back first. */

/* Keeps the patch there is now as the one to go back to. The caller holds the
 * overlay's lock and then saves the new patch. */
int c300x_overlay_trial_begin(const char *target, char *error, size_t error_len);
/* The boot step, before any patch is laid over. */
void c300x_overlay_trial_boot(void);
/* The target's new patch waits for the next boot. */
int c300x_overlay_trial_waits(const char *target);

/* trial: prints "none|prepared|trial RESULT", with the outcome of the last
 * one; trial-confirm; trial-withdraw: the patch from before is back with the
 * next boot; trial-forget TARGET: the original is. */
int c300x_overlay_trial_cli(int argc, char **argv, char *error, size_t error_len);

#endif
