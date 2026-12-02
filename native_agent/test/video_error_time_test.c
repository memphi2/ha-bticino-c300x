#include "../src/video_rtsp.h"
#include "../src/media_bridge.h"
#include "../src/media_unit.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

bool c300x_media_bridge_start(const struct c300x_config *config, struct c300x_video *video)
{
    (void)config; (void)video;
    return true;
}
void c300x_media_bridge_stop(struct c300x_video *video) { (void)video; }
bool c300x_media_ring_receiver_start(const struct c300x_config *config, struct c300x_video *video)
{
    (void)config; (void)video;
    return true;
}
void c300x_media_ring_receiver_stop(struct c300x_video *video) { (void)video; }
bool c300x_media_home_call_start(const struct c300x_config *config, struct c300x_video *video, int seconds)
{
    (void)config; (void)video; (void)seconds;
    return false;
}
void c300x_media_home_call_stop(struct c300x_video *video) { (void)video; }
void c300x_media_session_stop(struct c300x_video *video) { (void)video; }
void c300x_media_session_note_explicit_activate(struct c300x_video *video) { (void)video; }
bool c300x_media_session_keepalive(struct c300x_video *video, bool audio)
{
    (void)video; (void)audio;
    return false;
}
bool c300x_media_session_resume_parked_rtsp(struct c300x_video *video, bool audio)
{
    (void)video; (void)audio;
    return false;
}
bool c300x_media_ring_call_answer(struct c300x_video *video) { (void)video; return false; }
void c300x_media_ring_call_hangup(struct c300x_video *video) { (void)video; }
bool c300x_media_talkback_running(const struct c300x_video *video) { (void)video; return false; }
bool c300x_media_ring_call_active(const struct c300x_video *video) { (void)video; return false; }
void c300x_media_bridge_status(const struct c300x_video *video, struct c300x_video_status *status)
{
    (void)video; (void)status;
}
int c300x_media_target_decode(const char *key, char *where, size_t len)
{
    (void)key;
    if (len > 0) where[0] = '\0';
    return 0;
}
void c300x_media_unit_forget(void) {}
int c300x_media_unit_other(const char *devaddr) { (void)devaddr; return 0; }
int c300x_media_session_keeps(const char *target) { return !c300x_media_unit_other(target); }
int c300x_media_unit_request(const char *devaddr, const char *fallback, char *out, size_t out_len)
{
    snprintf(out, out_len, "%s", devaddr && *devaddr ? devaddr : fallback ? fallback : "");
    return 1;
}

void c300x_media_unit_station(const char *fallback, char *out, size_t out_len)
{
    snprintf(out, out_len, "%s", fallback);
}
void c300x_station_view_unit(const struct c300x_config *config, char *out, size_t out_len)
{
    snprintf(out, out_len, "%s", config->video_sip_devaddr);
}

void c300x_station_view_no_answer(const struct c300x_config *config, const char *address,
                                  char silent[][C300X_MEDIA_TARGET_LEN], int count)
{
    (void)config; (void)address; (void)silent; (void)count;
}

static int failures;

static void expect(int ok, const char *what)
{
    if (!ok) {
        fprintf(stderr, "FAIL: %s\n", what);
        failures++;
    }
}

static int iso_utc_within(const char *value, time_t before, time_t after)
{
    struct tm tm;
    memset(&tm, 0, sizeof(tm));
    if (strlen(value) != 20 || value[19] != 'Z') return 0;
    if (sscanf(value, "%4d-%2d-%2dT%2d:%2d:%2d", &tm.tm_year, &tm.tm_mon, &tm.tm_mday,
               &tm.tm_hour, &tm.tm_min, &tm.tm_sec) != 6) return 0;
    tm.tm_year -= 1900;
    tm.tm_mon -= 1;
    time_t at = timegm(&tm);
    return at >= before && at <= after;
}

int main(void)
{
    struct c300x_config config;
    struct c300x_video_status status;
    memset(&config, 0, sizeof(config));
    config.video_enabled = 1;
    struct c300x_video *video = c300x_video_create(&config, NULL, 0);
    expect(video != NULL, "video created");
    if (video == NULL) return 1;

    memset(&status, 0x5a, sizeof(status));
    c300x_video_status(video, &status);
    expect(status.last_error[0] == '\0', "no code before a failure");
    expect(status.last_error_at[0] == '\0', "no time before a failure");

    time_t before = time(NULL);
    c300x_video_bridge_set_error(video, "ondemand_sip_setup_failed:answer_486");
    time_t after = time(NULL);
    c300x_video_status(video, &status);
    expect(strcmp(status.last_error, "ondemand_sip_setup_failed:answer_486") == 0, "code reported");
    expect(iso_utc_within(status.last_error_at, before, after), "time of the failure reported");

    c300x_video_bridge_media_started(video, 1);
    memset(&status, 0x5a, sizeof(status));
    c300x_video_status(video, &status);
    expect(status.last_error[0] == '\0', "a started session clears the code");
    expect(status.last_error_at[0] == '\0', "a started session clears the time");

    before = time(NULL);
    expect(c300x_video_home_call_start(video, 10) == 0, "home call start fails in the stub");
    after = time(NULL);
    c300x_video_status(video, &status);
    expect(strcmp(status.last_error, "home_call_start_failed") == 0, "fallback code reported");
    expect(iso_utc_within(status.last_error_at, before, after), "time of the fallback code reported");

    c300x_video_destroy(video);
    if (failures == 0) printf("ok\n");
    return failures == 0 ? 0 : 1;
}
