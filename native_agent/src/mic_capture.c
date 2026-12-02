#include "mic_capture.h"
#include "announce.h"
#include "announce_file.h"
#include "camera_update_guard.h"
#include "mic_capture_device.h"
#include "mic_cue.h"
#include "time_util.h"

#include <signal.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define STOPPED C300X_MIC_STOPPED
#define YIELDED C300X_MIC_YIELDED

/* Seconds the device's software gets to set its sound path after the capture gave way. */
#define YIELD_DELAY_SECONDS "3"

void c300x_mic_capture_init(struct c300x_mic_capture *mic)
{
    memset(mic, 0, sizeof(*mic));
    c300x_command_job_init(&mic->job);
    mic->result = "";
    mic->yield_delay_ms = 1000LL * atoi(c300x_announce_path("C300X_MIC_YIELD_DELAY", YIELD_DELAY_SECONDS));
}

static void restore_in(struct c300x_mic_capture *mic, long long delay_ms)
{
    mic->restore_due = 1;
    mic->restore_at_ms = c300x_monotonic_ms() + delay_ms;
}

void c300x_mic_capture_take_over(struct c300x_mic_capture *mic)
{
    mic->serving = 1;
    if (!c300x_mic_capture_known_device()) {
        return;
    }
    /* A killed capture, or what a killed agent had saved and not yet set back. */
    if (c300x_mic_capture_end_leftover() || c300x_mic_capture_has_state()) {
        restore_in(mic, 0);
    }
}

int c300x_mic_capture_capturing(const struct c300x_mic_capture *mic)
{
    return mic->job.pid > 0 && !mic->restoring;
}

int c300x_mic_capture_busy(const struct c300x_mic_capture *mic)
{
    return mic->job.pid > 0 || mic->restore_due;
}

int c300x_mic_capture_start(struct c300x_mic_capture *mic, const struct c300x_announce *announce,
    struct c300x_video *video, int client_fd, int cue, const char **error)
{
    *error = "unsupported";
    if (!c300x_mic_capture_supported(mic)) {
        return 0;
    }
    /* One owner of the sound path: the microphone itself, a sound the agent
     * plays, the device after a ring, or media the agent runs on the device. */
    *error = c300x_mic_capture_busy(mic) ? "busy" : c300x_announce_busy(announce) ? "announcement_busy"
        : announce->ring_until_ms > c300x_monotonic_ms() ? "ring_busy"
        : c300x_camera_update_media_busy(video) ? "media_busy" : NULL;
    if (*error == NULL && cue && !c300x_mic_cue_supported()) {
        *error = "cue_unsupported";
    }
    if (*error != NULL) {
        return 0;
    }
    *error = "start_failed";
    if (!c300x_mic_capture_start_script(&mic->job, client_fd, cue)) {
        return 0;
    }
    mic->cue = cue;
    mic->close_cue = 0;
    mic->restoring = 0;
    mic->ending = 0;
    mic->result = "";
    return 1;
}

/* The whole process group: the shell and the recorder end at the same moment. */
static void end_job(struct c300x_mic_capture *mic, int why)
{
    /* A stop does not turn a capture that gave way into a plain stop. */
    mic->ending = mic->ending == YIELDED ? YIELDED : why;
    (void)kill(-mic->job.pid, SIGKILL);
}

void c300x_mic_capture_stop(struct c300x_mic_capture *mic)
{
    if (c300x_mic_capture_capturing(mic)) {
        end_job(mic, STOPPED);
    }
}

void c300x_mic_capture_yield(struct c300x_mic_capture *mic)
{
    if (mic->job.pid > 0) {
        int captured = !mic->restoring && mic->ending == 0;

        end_job(mic, YIELDED);
        if (captured) {
            /* The device's software finds the sound device free. */
            c300x_mic_capture_wait_closed();
        }
    } else if (mic->restore_due) {
        /* A setting back not yet begun: the device sets its sound path itself now. */
        mic->close_cue = 0;
        c300x_mic_capture_drop_state();
        restore_in(mic, mic->yield_delay_ms);
    }
}

void c300x_mic_capture_door_frame(struct c300x_mic_capture *mic, const char *frame)
{
    /* A call is set up (ring, intercom, camera view) or answered. */
    if (c300x_announce_frame_takes_speaker(frame)) {
        c300x_mic_capture_yield(mic);
    }
}

int c300x_mic_capture_prepare(const struct c300x_mic_capture *mic, struct pollfd *fd)
{
    int timeout = c300x_command_job_prepare(&mic->job, fd);
    long long left;

    if (mic->job.pid != 0 || !mic->restore_due) {
        return timeout;
    }
    /* Also a setting back that could not start: tried again within a second. */
    left = mic->restore_at_ms - c300x_monotonic_ms();
    return left > 0 && left < 1000 ? (int)left : 1000;
}

/* The job has ended: the capture's result, then the setting back it needs. */
static void job_over(struct c300x_mic_capture *mic)
{
    int status = mic->job.exit_status, timed_out = mic->job.timed_out;
    int restored = mic->restoring, ending = mic->ending;
    int yielded = ending == YIELDED || (!restored && !timed_out && status == C300X_MIC_EXIT_YIELDED);

    c300x_command_job_close(&mic->job);
    c300x_command_job_init(&mic->job);
    mic->restoring = 0;
    mic->ending = 0;
    if (!restored) {
        mic->result = c300x_mic_capture_result_of(ending, timed_out, status);
    }
    if (yielded) {
        /* The device has its sound path: nothing is set back. Only a sound
         * state the capture may have left is switched off once it is idle. */
        c300x_mic_capture_drop_state();
        restore_in(mic, mic->yield_delay_ms);
    } else if (!restored && ending == 0 && !timed_out && status == C300X_MIC_EXIT_DEVICE_BUSY) {
        /* Nothing was switched. */
        c300x_mic_capture_drop_state();
    } else if (!restored) {
        /* The microphone was on and its end is the capture's own: the second tone. */
        mic->close_cue = mic->cue && (ending == STOPPED || timed_out || status == 0 || status == 8);
        restore_in(mic, 0);
    }
}

static void start_restore(struct c300x_mic_capture *mic, long long now)
{
    long long left = mic->restore_at_ms - now;

    /* Recovery bypasses the HTTP capability check. */
    if (!c300x_mic_capture_known_device()) {
        mic->restore_due = 0;
        return;
    }
    mic->restoring = c300x_mic_capture_start_restore(&mic->job, left > 0 ? (int)((left + 999) / 1000) : 0,
        mic->close_cue);
    if (mic->restoring) {
        mic->close_cue = 0;
        mic->restore_due = 0;
        mic->ending = 0;
    }
}

void c300x_mic_capture_tick(struct c300x_mic_capture *mic, struct c300x_video *video)
{
    if (mic->job.pid != 0) {
        /* A view, a call or an answer the agent itself started on the device.
         * Without a saved state the job only looks at the device: it may. */
        if (mic->ending == 0 && (!mic->restoring || c300x_mic_capture_has_state())
            && c300x_camera_update_media_busy(video)) {
            c300x_mic_capture_yield(mic);
        }
        c300x_command_job_tick(&mic->job);
        if (!mic->job.complete || mic->job.pid != 0) {
            return;
        }
        job_over(mic);
    }
    if (mic->restore_due && c300x_monotonic_ms() >= mic->restore_at_ms) {
        start_restore(mic, c300x_monotonic_ms());
    }
}

void c300x_mic_capture_close(struct c300x_mic_capture *mic)
{
    /* An agent that never had the API port leaves the capture of the one that has. */
    if (!mic->serving) {
        return;
    }
    if (c300x_mic_capture_capturing(mic)) {
        end_job(mic, STOPPED);
        c300x_mic_capture_wait_closed();
        for (int round = 0; round < 200 && mic->job.pid != 0; round++) {
            c300x_command_job_tick(&mic->job);
            if (mic->job.pid != 0) {
                (void)usleep(10000);
            }
        }
        job_over(mic);
    }
    /* A setting back under way finishes on its own; one that is due starts
     * now and does the same, or the next agent finds the saved state. */
    if (mic->job.pid == 0 && mic->restore_due) {
        start_restore(mic, c300x_monotonic_ms());
    }
    mic->job.pid = 0;
}
