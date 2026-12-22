/* One verdict for "the station is quiet" before every automatic restart: the
 * station's own call state and calls on the bus, also those that began before
 * the agent started, and the agent's own activity. The display's maintenance
 * writes wait for the C100X display job as the API's do. */
#include "../src/c100x_activation.h"
#include "../src/c100x_gui_presence.h"
#include "../src/http_c100x_display.h"
#include "../src/http_overlay_reboot.h"
#include "../src/http_service_commands.h"
#include "../src/station_busy.h"
#include "../src/station_quiet.h"
#include "../src/station_state.h"

#include <assert.h>
#include <stdio.h>
#include <string.h>

enum { CALL, MEDIA, ANNOUNCE, MIC, MAINTENANCE, KINDS };
static int busy[KINDS];
static const char *hub_quiet;
static long long now_ms = 1000;
static int scheduled, sent_status;
static const char *seen_station_busy = "unset";
static char sent_body[256];

int __wrap_c300x_call_hub_busy(struct c300x_call_hub *hub) { (void)hub; return busy[CALL]; }
const char *__wrap_c300x_call_hub_quiet(struct c300x_call_hub *hub, long long now)
{
    (void)hub;
    (void)now;
    return hub_quiet;
}
int __wrap_c300x_camera_update_media_busy(struct c300x_video *video) { (void)video; return busy[MEDIA]; }
int __wrap_c300x_announce_busy(const struct c300x_announce *announce) { (void)announce; return busy[ANNOUNCE]; }
int __wrap_c300x_mic_capture_busy(const struct c300x_mic_capture *mic) { (void)mic; return busy[MIC]; }
int __wrap_c300x_http_maintenance_busy(const struct c300x_http_maintenance *owner)
{
    (void)owner;
    return busy[MAINTENANCE];
}
long long __wrap_c300x_monotonic_ms(void) { return now_ms; }
int __wrap_c300x_overlay_takeover_pending(void) { return 1; }
int __wrap_c300x_overlay_takeover_reboot_claim(void) { return 1; }
int __wrap_c100x_activation_tick(struct c100x_activation *activation, const struct c100x_activation_inputs *inputs)
{
    (void)activation;
    seen_station_busy = inputs->station_busy;
    return 0;
}
int __wrap_c300x_device_identity_allows_writes(void) { return 1; }
int __wrap_c300x_stock_gui_peer(int fd) { return fd == 7; }
int __wrap_maintenance_authorized(const struct c300x_config *config, const struct request *request)
{
    (void)config;
    (void)request;
    return 1;
}
void __wrap_c300x_http_send_json(int fd, int status, const char *reason, const char *body)
{
    assert(fd == 7 && reason != NULL);
    sent_status = status;
    snprintf(sent_body, sizeof(sent_body), "%s", body);
}

static int schedule(const char *program, const char *argument, int delay_ms)
{
    (void)program;
    (void)argument;
    (void)delay_ms;
    scheduled++;
    return 1;
}

static void prepare(struct request *request, const char *method, const char *path, const char *body)
{
    memset(request, 0, sizeof(*request));
    snprintf(request->method, sizeof(request->method), "%s", method);
    snprintf(request->path, sizeof(request->path), "%s", path);
    snprintf(request->body, sizeof(request->body), "%s", body);
}

static int display(struct c300x_config *config, const char *method, const char *path, int writing)
{
    static struct c300x_http_maintenance owner;
    static struct request request;
    memset(&owner, 0, sizeof(owner));
    prepare(&request, method, path, "");
    snprintf(request.headers, sizeof(request.headers), "X-C300X-UI: settings-v1\r\n");
    sent_status = 0;
    (void)c300x_display_maintenance(&owner, 7, config, &request, writing, schedule);
    return sent_status;
}

/* POST /api/v1/maintenance/reboot: the answer's status. */
static int reboot(struct c300x_config *config, const char *body, const struct c300x_station_activity *activity)
{
    static struct c300x_http_maintenance owner;
    static struct request request;
    memset(&owner, 0, sizeof(owner));
    owner.client_fd = -1;
    prepare(&request, "POST", "/api/v1/maintenance/reboot", body);
    sent_status = 0;
    assert(c300x_http_service_commands_route(&owner, 7, config, &request, schedule, activity));
    return sent_status;
}

static void test_the_bus_tells_calls_also_from_before_the_start(void)
{
    struct c300x_station_quiet quiet;
    long long now = 10 * 60000;

    memset(&quiet, 0, sizeof(quiet));
    /* Neither seen nor answered since the agent started. */
    assert(!strcmp(c300x_station_quiet_reason(&quiet, C300X_STATION_STATE_UNKNOWN, now), "call_state_unknown"));
    /* The answer to the question at the start: a conversation runs. The
     * first state is no change. */
    c300x_station_quiet_state(&quiet, C300X_STATION_STATE_UNKNOWN, 6, now);
    assert(!strcmp(c300x_station_quiet_reason(&quiet, 6, now), "call_active"));
    /* Answering machine, recording and playback hold it as well. */
    assert(!strcmp(c300x_station_quiet_reason(&quiet, 7, now), "call_active"));
    assert(!strcmp(c300x_station_quiet_reason(&quiet, 9, now), "call_active"));
    assert(!strcmp(c300x_station_quiet_reason(&quiet, 12, now), "call_active"));
    /* Back to idle: the quiet window runs from the change. */
    c300x_station_quiet_state(&quiet, 6, 0, now);
    assert(!strcmp(c300x_station_quiet_reason(&quiet, 0, now + C300X_STATION_QUIET_MS - 1), "call_recent"));
    assert(c300x_station_quiet_reason(&quiet, 0, now + C300X_STATION_QUIET_MS) == NULL);

    /* An idle station that was idle from the start: quiet at once. */
    memset(&quiet, 0, sizeof(quiet));
    c300x_station_quiet_state(&quiet, C300X_STATION_STATE_UNKNOWN, 0, now);
    assert(c300x_station_quiet_reason(&quiet, 0, now) == NULL);

    /* A call frame without its end holds it up to the hold time. */
    c300x_station_quiet_frame(&quiet, "*8*1#1#4#21*10##", now);
    assert(!strcmp(c300x_station_quiet_reason(&quiet, 0, now + C300X_STATION_CALL_HOLD_MS - 1), "call_active"));
    assert(c300x_station_quiet_reason(&quiet, 0, now + C300X_STATION_CALL_HOLD_MS) == NULL);
    c300x_station_quiet_frame(&quiet, "*8*2#1#4#21*10##", now);
    c300x_station_quiet_frame(&quiet, "*8*3#1#4#21*10##", now + 1000);
    assert(!strcmp(c300x_station_quiet_reason(&quiet, 0, now + 1000), "call_recent"));
    /* A lock or a light frame is no call. */
    c300x_station_quiet_frame(&quiet, "*8*19*21##", now + C300X_STATION_QUIET_MS);
    c300x_station_quiet_frame(&quiet, "*1*1*12##", now + C300X_STATION_QUIET_MS);
    assert(c300x_station_quiet_reason(&quiet, 0, now + 1000 + C300X_STATION_QUIET_MS) == NULL);
}

int main(void)
{
    static struct c300x_config config;
    static struct c100x_activation activation;
    struct c100x_gui_presence presence;
    struct c300x_station_activity activity = {0, 0, 0, 0, 0, 1};
    const char *const station[] = {"call_state_unknown", "call_active", "call_recent"};

    test_the_bus_tells_calls_also_from_before_the_start();
    memset(&presence, 0, sizeof(presence));
    presence.fd = -1;
    activation.enabled = 1;
    config.maintenance_enabled = config.maintenance_reboot_enabled = 1;
    /* The first step only starts the agent's own wait. */
    c300x_overlay_reboot_step(&config, &activity, schedule);
    assert(scheduled == 0);

    /* The station's own calls and the agent's activity: one verdict. */
    for (int kind = 0; kind < KINDS + 3; kind++) {
        const char *reason = kind < KINDS ? "station_busy" : station[kind - KINDS];
        if (kind < KINDS) busy[kind] = 1;
        else hub_quiet = reason;
        assert(c300x_station_busy(&activity));
        assert(!strcmp(c300x_station_busy_reason(&activity), reason));
        /* The C100X display's reboot sees the same verdict. */
        c100x_display_step(&activation, &config, &activity, &presence, schedule);
        assert(seen_station_busy != NULL && !strcmp(seen_station_busy, reason));
        /* The reboot for an earlier agent's patches waits for it. */
        now_ms += 60000;
        c300x_overlay_reboot_step(&config, &activity, schedule);
        assert(scheduled == 0);
        /* So does Home Assistant's reboot that asks for a quiet station. */
        assert(reboot(&config, "{\"confirm\":\"reboot\",\"only_if_idle\":true}", &activity) == 409);
        assert(strstr(sent_body, "\"station_busy\"") != NULL);
        if (kind < KINDS) busy[kind] = 0;
        else hub_quiet = NULL;
    }
    /* Without the bus frames the station's calls cannot be seen. */
    activity.door_events = 0;
    assert(!strcmp(c300x_station_busy_reason(&activity), "call_state_unknown"));
    activity.door_events = 1;

    assert(!c300x_station_busy(&activity));
    c100x_display_step(&activation, &config, &activity, &presence, schedule);
    assert(seen_station_busy == NULL);
    now_ms += 60000;
    c300x_overlay_reboot_step(&config, &activity, schedule);
    assert(scheduled == 1);

    /* A reboot without only_if_idle goes ahead on a busy station. */
    hub_quiet = "call_active";
    assert(reboot(&config, "{\"confirm\":\"reboot\"}", &activity) == 202 && scheduled == 2);
    hub_quiet = NULL;
    assert(reboot(&config, "{\"confirm\":\"reboot\",\"only_if_idle\":true}", &activity) == 202 && scheduled == 3);

    /* While the display files are written, the display's maintenance writes
     * wait as the API's do; reading stays open. */
    assert(display(&config, "POST", "/ui/maintenance/reboot", 1) == 409);
    assert(strstr(sent_body, "\"maintenance_busy\"") != NULL);
    assert(display(&config, "GET", "/ui/maintenance", 1) == 200);
    puts("ok");
    return 0;
}
