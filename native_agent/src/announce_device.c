#include "announce_device.h"
#include "announce.h"
#include "announce_file.h"
#include "json_util.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int c300x_announce_start_play(struct c300x_command_job *job, int gain, int seconds, int timeout_ms)
{
    char gain_text[16], seconds_text[16];
    char *argv[] = {"/bin/sh", "-c", (char *)c300x_announce_play_script(), "c300x-announce", (char *)c300x_announce_file(),
        gain_text, seconds_text, NULL};

    snprintf(gain_text, sizeof(gain_text), "%d", gain);
    snprintf(seconds_text, sizeof(seconds_text), "%d", seconds);
    return c300x_command_job_start_output(job, argv[0], argv, timeout_ms);
}

int c300x_announce_read_gain(const char *output)
{
    const char *line = strstr(output, "gain=");
    char *end;
    long gain;

    if (line == NULL) {
        return -1;
    }
    gain = strtol(line + 5, &end, 10);
    return end != line + 5 && (*end == '\n' || *end == '\0') && gain >= 0 && gain <= 255 ? (int)gain : -1;
}

const char *c300x_announce_result_of(int ending, int status)
{
    if (ending == C300X_ANNOUNCE_PREEMPTED || ending == C300X_ANNOUNCE_STOPPED) {
        return ending == C300X_ANNOUNCE_PREEMPTED ? "preempted" : "stopped";
    }
    return status == 0 ? "played" : status == 3 ? "device_busy" : status == 4 ? "sound_path_failed"
        : status == 5 ? "play_failed" : "failed";
}

/* The device let the agent have its speaker and the play script switched it on. */
int c300x_announce_started(const struct c300x_announce *announce)
{
    return c300x_announce_playing(announce) && strstr(announce->job.output, "speaker=on") != NULL;
}

void c300x_announce_status_json(const struct c300x_announce *announce, int duration_ms, char *body, size_t size)
{
    snprintf(body, size,
        "{\"ok\":true,\"supported\":%s,\"playing\":%s,\"started\":%s,\"busy\":%s,\"result\":\"%s\","
        "\"duration_ms\":%d,\"max_bytes\":%d}\n",
        JSON_BOOL(c300x_announce_supported(announce)), JSON_BOOL(c300x_announce_playing(announce)),
        JSON_BOOL(c300x_announce_started(announce)), JSON_BOOL(c300x_announce_busy(announce)),
        announce->result, duration_ms, C300X_ANNOUNCE_MAX_BYTES);
}
