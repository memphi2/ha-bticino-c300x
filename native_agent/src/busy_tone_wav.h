#ifndef C300X_BUSY_TONE_WAV_H
#define C300X_BUSY_TONE_WAV_H

#include <stddef.h>

/* The agent's soft two-note tone as a WAV file, made in the sample format of
 * the station tone it replaces (busy_tone.h). It needs nothing of the station,
 * so the overlay can make it again from an original at every start. */

/* 16-bit PCM in one or two channels at 8 to 48 kHz; 0 for any other file. */
int c300x_busy_tone_format(const unsigned char *data, size_t len, unsigned *rate, unsigned *channels);
/* The soft tone for a sample format; NULL for one it does not make. */
unsigned char *c300x_busy_tone_wav(unsigned rate, unsigned channels, size_t *len);
/* The soft tone in the sample format of a station tone; NULL for any other file. */
unsigned char *c300x_busy_tone_like(const unsigned char *original, size_t original_len, size_t *len);

#endif
