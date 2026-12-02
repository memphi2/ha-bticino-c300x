#ifndef C300X_MIC_CAPTURE_H
#define C300X_MIC_CAPTURE_H

#include "command_job.h"

struct c300x_announce;
struct c300x_video;

/* The stream: signed 16 bit little endian, the microphone on channel 0. */
#define C300X_MIC_CAPTURE_RATE 8000
#define C300X_MIC_CAPTURE_CHANNELS 2
#define C300X_MIC_CAPTURE_SECONDS 20

struct c300x_mic_capture {
    struct c300x_command_job job;
    int restoring;     /* the job sets the audio chip back */
    int ending;        /* why the agent ended the job, 0 if it did not */
    int restore_due;   /* a setting back is to start at restore_at_ms */
    long long restore_at_ms;
    long long yield_delay_ms; /* the device has its sound path to itself this long after a yield */
    int door_events;   /* the agent hears door calls and can give way to them */
    int serving;       /* this agent has the API port and so the microphone */
    int cue;           /* the capture has the tones: one before the microphone, one after it */
    int close_cue;     /* the setting back that is due begins with the second tone */
    const char *result;
};

void c300x_mic_capture_init(struct c300x_mic_capture *mic);
/* Once this agent is the one that serves the device: ends the capture an
 * agent before it left behind and sets back what that one had saved. */
void c300x_mic_capture_take_over(struct c300x_mic_capture *mic);
int c300x_mic_capture_supported(const struct c300x_mic_capture *mic);
/* For the capabilities: 0 no capture, 1 a capture, 2 one that can have the tones. */
int c300x_mic_capture_offer(const struct c300x_mic_capture *mic);
int c300x_mic_capture_capturing(const struct c300x_mic_capture *mic);
/* Capturing, or setting the audio chip back: nothing new is taken. */
int c300x_mic_capture_busy(const struct c300x_mic_capture *mic);
/* Starts the capture with client_fd as its output, with cue after a tone on
 * the station and with a second one once it has ended (none after it gave
 * way). On 1 the client's socket is the capture's: the agent's descriptor no
 * longer leads to it. */
int c300x_mic_capture_start(struct c300x_mic_capture *mic, const struct c300x_announce *announce,
    struct c300x_video *video, int client_fd, int cue, const char **error);
/* Ends the capture; the audio chip is set back. */
void c300x_mic_capture_stop(struct c300x_mic_capture *mic);
/* The device takes its sound path: the capture ends at once, nothing is set back. */
void c300x_mic_capture_yield(struct c300x_mic_capture *mic);
/* Every frame of the door entry bus: one that takes the speaker ends the capture. */
void c300x_mic_capture_door_frame(struct c300x_mic_capture *mic, const char *frame);
int c300x_mic_capture_prepare(const struct c300x_mic_capture *mic, struct pollfd *fd);
/* Also gives way to media the agent itself started on the device. */
void c300x_mic_capture_tick(struct c300x_mic_capture *mic, struct c300x_video *video);
void c300x_mic_capture_close(struct c300x_mic_capture *mic);

#endif
