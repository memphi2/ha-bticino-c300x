#ifndef C300X_AUDIO_LEVEL_H
#define C300X_AUDIO_LEVEL_H

#include <stddef.h>
#include <stdint.h>

/* The two level settings for the door station's sound toward Home
 * Assistant, the same on every station and codec:
 * door level: stock, +3, +6, +9 or +12 dB; in the audio chip where the
 *   station has the lever, else the same dB in software;
 * fine adjustment: -10..+10 dB, always in software.
 * The software stage applies fine + door level - what the chip adds right
 * now, so the result is the same whichever path carries the door level.
 * The hum filter (C300X_HUM_FILTER_*: off, mild, strong) works in the audio
 * chip only. The hum notch bank (audio_notch.h) works in the software stage,
 * on every station, before the gain. */
#define C300X_DOOR_LEVEL_MAX_DB 12
#define C300X_DOOR_LEVEL_STEP_DB 3
#define C300X_FINE_GAIN_MIN_DB (-10)
#define C300X_FINE_GAIN_MAX_DB 10
#define C300X_AUDIO_LEVEL_JSON_MAX 384

/* At agent start, before the media threads: reads the level back from the
 * hook and brings a hook of an older template to this agent's, so the
 * packet path never writes. */
void c300x_audio_level_start(void);
int c300x_audio_level_valid(int door_level_db, int fine_gain_db);
/* Gain can fall back to software. A supported chip filter must match the
 * installed setting; on a model without one the preference is only kept. */
int c300x_audio_level_set(int door_level_db, int fine_gain_db, int hum);
/* The notch bank from the grid's step in mHz and its top in Hz, step 0 for
 * none; 0 for a bank out of range. In RAM only: Home Assistant sends it again. */
int c300x_audio_level_set_notch(int step_mhz, int top_hz);
/* "off", "mild", "strong"; parse gives -1 for anything else. */
const char *c300x_hum_filter_name(int hum);
int c300x_hum_filter_parse(const char *name);
/* {"door_level_db":..,"fine_gain_db":..,"door_level_path":..,"chip_lever":..,
 *  "chip_gain_db":..,"software_gain_db":..,"hum_filter":..,
 *  "hum_filter_supported":..,"hum_notch":{"step_mhz":..,"top_hz":..,"notches":..}|null,
 *  "hum_notch_supported":true} */
size_t c300x_audio_level_json(char *out, size_t out_len);
/* Per audio packet toward Home Assistant: PCMU in place, or linear samples
 * encoded to PCMU. apply 0 leaves the level alone (calls with the home).
 * With apply the samples go to a running hum learning first, then through
 * the notches and the gain. */
void c300x_audio_level_pcmu(unsigned char *data, size_t len, int apply);
void c300x_audio_level_to_pcmu(const int16_t *samples, unsigned char *out, size_t count, int apply);
/* A doorbell media session with the door level starts or ends: the next
 * packet reads the chip at once and starts the frequent reads; the notches
 * start from rest. */
void c300x_audio_level_session_boundary(void);

#endif
