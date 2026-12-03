#ifndef C300X_MIC_CAPTURE_DEVICE_H
#define C300X_MIC_CAPTURE_DEVICE_H

#include <stddef.h>

struct c300x_command_job;
struct c300x_mic_capture;

/* Arguments: state directory, seconds to record, sound device, the chip tool's library path or empty,
 * 1 for the tone before the microphone or empty. */
extern const char C300X_MIC_CAPTURE_SCRIPT[];
/* Arguments: state directory, seconds to wait first, then as above: the tone before the setting back. */
extern const char C300X_MIC_RESTORE_SCRIPT[];
/* The same for firmware 3.0.x, which tells only by its device nodes whether the card is in use. */
extern const char C300X_MIC_CAPTURE_SCRIPT_SHARED[];
extern const char C300X_MIC_RESTORE_SCRIPT_SHARED[];
/* Where the sound driver tells whether its capture side is open. */
#define C300X_MIC_CAPTURE_PCM_STATUS "/proc/asound/card0/pcm0c/sub0/status"
/* The names the two scripts run under: a later agent finds them by these. */
#define C300X_MIC_CAPTURE_NAME "c300x-mic"
#define C300X_MIC_RESTORE_NAME "c300x-mic-off"
/* Why the agent ended a job itself. */
enum { C300X_MIC_STOPPED = 1, C300X_MIC_YIELDED = 2 };
/* The capture script's own word for a device that took its sound path back. */
#define C300X_MIC_EXIT_YIELDED 7
#define C300X_MIC_EXIT_DEVICE_BUSY 3

/* The device has a microphone path the agent knows. */
int c300x_mic_capture_known_device(void);
/* The tmpfs directory of the saved state, and the state file in it. */
const char *c300x_mic_capture_state_dir(void);
void c300x_mic_capture_drop_state(void);
int c300x_mic_capture_has_state(void);
/* The capture script with client_fd as its output; then the agent's
 * descriptor of that number is no longer the client's socket. */
int c300x_mic_capture_start_script(struct c300x_command_job *job, int client_fd, int cue);
int c300x_mic_capture_start_restore(struct c300x_command_job *job, int delay_seconds, int cue);
/* How a capture ended. */
const char *c300x_mic_capture_result_of(int ending, int timed_out, int status);
/* Waits, at most a third of a second, until the sound device's capture side is closed. */
void c300x_mic_capture_wait_closed(void);
void c300x_mic_capture_status_json(const struct c300x_mic_capture *mic, char *body, size_t size);
/* Ends the capture or setting back of an agent that was killed or restarted; 1 if one was found. */
int c300x_mic_capture_end_leftover(void);

#endif
