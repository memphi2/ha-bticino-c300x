#ifndef C300X_PORTAL_SAVES_H
#define C300X_PORTAL_SAVES_H

#include <stddef.h>

/* The station's portal program (bt_mhportal on the Classe 300X; the Classe
 * 100X has none) saves its files every few minutes, mostly with the content
 * they already have. The agent lays a start script over the program that
 * starts the original with the library preload/unchanged_save.c, which leaves
 * those saves out. It takes effect when the station starts the program again,
 * at the latest with the next start of the station. Without the agent the
 * station starts the program as delivered.
 *
 * Writes the library next to the agent when it differs and lays the start
 * script when another one is in place. Nothing is laid without the program,
 * while the patches are held or before the takeover of an earlier agent's
 * changes. Returns 1 when nothing is left to do; error gets a short code. */
int c300x_portal_saves_start(char *error, size_t error_len);
/* "start": the step above; prints one JSON line. */
int c300x_portal_saves_cli(int argc, char **argv);

#endif
