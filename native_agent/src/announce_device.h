#ifndef C300X_ANNOUNCE_DEVICE_H
#define C300X_ANNOUNCE_DEVICE_H

#include <stddef.h>

struct c300x_announce;

/* The scripts for the station's firmware. Play: sound file, speaker gain,
 * seconds until aplay stops. Clean: sound file (only to tell agents apart),
 * seconds to wait first, the gain to set back or empty. */
const char *c300x_announce_play_script(void);
const char *c300x_announce_clean_script(void);
/* Why the agent ended a sound itself. */
enum { C300X_ANNOUNCE_STOPPED = 6, C300X_ANNOUNCE_PREEMPTED = 7 };

/* The speaker gain the play script reported, or -1. */
int c300x_announce_read_gain(const char *output);
/* How a sound ended, from why the agent ended it and the play script's exit status. */
const char *c300x_announce_result_of(int ending, int status);
struct c300x_command_job;
/* Starts the play script for the sound file with the speaker gain and the seconds to play. */
int c300x_announce_start_play(struct c300x_command_job *job, int gain, int seconds, int timeout_ms);
/* The status as the HTTP API answers it. */
void c300x_announce_status_json(const struct c300x_announce *announce, int duration_ms, char *body, size_t size);
/* Ends the play script or switching off of an agent that was killed or
 * restarted; 1 if one was found. A gain that was to be set back goes to *gain. */
int c300x_announce_end_leftover(int *gain);

#endif
