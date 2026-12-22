#ifndef C300X_BUSY_TONE_H
#define C300X_BUSY_TONE_H

#include <stddef.h>

/* The station's busy tone and its tone for a call or view it cannot make
 * now, or the agent's soft two-note tone laid over them, in the system image
 * and on the data partition.
 *
 * The soft tone is made by the agent in the sample format of each station
 * file and laid over that file (overlay.h): the station's files stay as they
 * are, and without the patches the station plays its own tones again. The
 * station opens a file each time it plays it, so a change counts from the
 * next tone.
 *
 * Functions return nonzero on success; error gets a short code. */

/* The station has a tone this agent can replace. */
int c300x_busy_tone_supported(void);
/* The soft tone is kept for a station tone. */
int c300x_busy_tone_soft(void);
int c300x_busy_tone_set(int soft, char *error, size_t error_len);

int c300x_busy_tone_cli(int argc, char **argv);

#endif
