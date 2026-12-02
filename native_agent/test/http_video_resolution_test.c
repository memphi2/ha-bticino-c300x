/* The video-resolution route as the agent serves it: the views it offers,
 * authorization, field mapping, persistence and refusals, through the
 * production dispatcher. */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../src/http.c"

#define API "Authorization: " "Bearer" " api-token\r\n"
#define MAINTENANCE "X-Bticino-C300X-Maintenance-Token: maintenance-token\r\n"

static struct c300x_config config;
static struct agent_runtime *runtime;

static void read_answer(int pair[2], char *response, size_t size)
{
    close(pair[0]);
    size_t used = 0;
    ssize_t count;
    while (used + 1 < size && (count = read(pair[1], response + used, size - 1 - used)) > 0) used += (size_t)count;
    close(pair[1]);
    assert(used > 0);
    response[used] = '\0';
}

static void call(const char *method, const char *headers, const char *body, const char *status,
                 const char *expected)
{
    static struct request request;
    char response[16384];
    int pair[2];
    memset(&request, 0, sizeof(request));
    snprintf(request.method, sizeof(request.method), "%s", method);
    snprintf(request.path, sizeof(request.path), "/api/v1/maintenance/video-resolution");
    snprintf(request.headers, sizeof(request.headers), "%s", headers);
    snprintf(request.body, sizeof(request.body), "%s", body);
    request.body_len = strlen(request.body);
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == 0);
    handle_api_request(pair[0], &config, runtime, &request);
    read_answer(pair, response, sizeof(response));
    if (strncmp(response + 9, status, strlen(status)) || strstr(response, expected) == NULL) {
        fprintf(stderr, "%s %s: expected %s %s, received %s\n", method, body, status, expected, response);
        assert(0);
    }
}

/* What the identity offers besides the two fields (argv): a separate Low
 * camera quality, and a camera resolution that can be switched. */
static int offers_low, camera_switchable;

static void expect(const char *response, const char *text, int present)
{
    if ((strstr(response, text) != NULL) != present) {
        fprintf(stderr, "expected %s%s in %s\n", present ? "" : "no ", text, response);
        assert(0);
    }
}

/* What Home Assistant is told the station offers. */
static void advertised(int live, int ring)
{
    static char response[65536];
    char want[128];
    int pair[2];
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == 0);
    api_capabilities(pair[0], &config, runtime);
    read_answer(pair, response, sizeof(response));
    snprintf(want, sizeof(want), "\"video_resolution_live\":%s,\"video_resolution_ring\":%s",
             live ? "true" : "false", ring ? "true" : "false");
    expect(response, want, 1);
    expect(response, "\"camera_quality_low\":true", offers_low && config.video_enabled);
    expect(response, camera_switchable ? "\"camera\":\"high_res\"" : "\"camera\":\"fixed\"", 1);
}

/* What a restarted agent would read from the saved file. */
static void stored(const char *path, int live, int ring)
{
    struct c300x_config loaded;
    char error[256] = "";
    assert(c300x_load_config(path, &loaded, error, sizeof(error)));
    assert(loaded.video_av_high_resolution == live && loaded.video_av_ring_high_resolution == ring);
}

/* Neither key: the API refuses; the API key alone or a wrong maintenance
 * key: maintenance refuses. Nothing is saved. */
static void refused_without_keys(const char *path)
{
    call("GET", "", "", "401", "");
    call("POST", "", "{\"live_high\":false,\"ring_high\":false}", "401", "");
    call("GET", API, "", "403", "\"error\":\"maintenance_unauthorized\"");
    call("POST", API, "{\"live_high\":false,\"ring_high\":false}", "403", "\"error\":\"maintenance_unauthorized\"");
    call("POST", API "X-Bticino-C300X-Maintenance-Token: wrong\r\n",
         "{\"live_high\":false,\"ring_high\":false}", "403", "\"error\":\"maintenance_unauthorized\"");
    assert(config.video_av_high_resolution == 1 && config.video_av_ring_high_resolution == 1);
    stored(path, 1, 1);
    assert(runtime->agent_write_count == 0);
}

/* Missing, empty or non-boolean values change nothing. */
static void bad_bodies(int live, int ring, unsigned writes, const char *path)
{
    const char *bad[] = {
        "", "{}", "{\"other\":true}", "{\"live_high\":\"low\",\"ring_high\":true}",
        "{\"live_high\":true,\"ring_high\":1}", "{\"live_high\":null}", "{\"ring_high\":\"high\"}",
    };
    for (size_t i = 0; i < sizeof(bad) / sizeof(bad[0]); ++i)
        call("POST", API MAINTENANCE, bad[i], "400", "\"error\":\"invalid_video_resolution\"");
    assert(config.video_av_high_resolution == live && config.video_av_ring_high_resolution == ring);
    stored(path, live, ring);
    assert(runtime->agent_write_count == writes);
}

static void both_views(const char *path)
{
    advertised(1, 1);
    refused_without_keys(path);
    call("GET", API MAINTENANCE, "", "200", "{\"ok\":true,\"live_high\":true,\"ring_high\":true}");

    /* Each field sets its own view, in the running agent and in the file. */
    call("POST", API MAINTENANCE, "{\"live_high\":false,\"ring_high\":true}", "200",
         "{\"ok\":true,\"live_high\":false,\"ring_high\":true}");
    assert(config.video_av_high_resolution == 0 && config.video_av_ring_high_resolution == 1);
    stored(path, 0, 1);
    assert(runtime->agent_write_count == 1);
    call("POST", API MAINTENANCE, "{\"live_high\":true,\"ring_high\":false}", "200",
         "{\"ok\":true,\"live_high\":true,\"ring_high\":false}");
    assert(config.video_av_high_resolution == 1 && config.video_av_ring_high_resolution == 0);
    stored(path, 1, 0);
    assert(runtime->agent_write_count == 2);
    /* One field alone leaves the other as it is. */
    call("POST", API MAINTENANCE, "{\"ring_high\":true}", "200", "{\"ok\":true,\"live_high\":true,\"ring_high\":true}");
    stored(path, 1, 1);
    call("POST", API MAINTENANCE, "{\"live_high\":false}", "200", "{\"ok\":true,\"live_high\":false,\"ring_high\":true}");
    stored(path, 0, 1);
    assert(runtime->agent_write_count == 4);

    /* The same values again: no write. */
    call("POST", API MAINTENANCE, "{\"live_high\":false,\"ring_high\":true}", "200", "\"ring_high\":true");
    assert(runtime->agent_write_count == 4);
    bad_bodies(0, 1, 4, path);
    call("PUT", API MAINTENANCE, "{\"live_high\":true,\"ring_high\":true}", "405", "method_not_allowed");

    /* Without video no view has a High picture to choose. */
    config.video_enabled = 0;
    advertised(0, 0);
    call("GET", API MAINTENANCE, "", "409", "\"error\":\"video_resolution_unsupported\"");
}

/* A Qt 4 station other than 1.7.19 and 2.0.2 (1.7.17): Live view as the
 * former Camera resolution select, no Doorbell calls. */
static void live_view_only(const char *path)
{
    advertised(1, 0);
    refused_without_keys(path);
    call("GET", API MAINTENANCE, "", "200", "{\"ok\":true,\"live_high\":true}\n");
    call("POST", API MAINTENANCE, "{\"live_high\":false}", "200", "{\"ok\":true,\"live_high\":false}\n");
    assert(config.video_av_high_resolution == 0);
    stored(path, 0, 1);
    assert(runtime->agent_write_count == 1);
    call("POST", API MAINTENANCE, "{\"ring_high\":false}", "409",
         "{\"ok\":false,\"error\":\"video_resolution_unsupported\",\"field\":\"ring_high\"}");
    call("POST", API MAINTENANCE, "{\"live_high\":true,\"ring_high\":false}", "409", "\"field\":\"ring_high\"");
    assert(config.video_av_high_resolution == 0 && config.video_av_ring_high_resolution == 1);
    stored(path, 0, 1);
    assert(runtime->agent_write_count == 1);
    bad_bodies(0, 1, 1, path);
}

/* 3.0.x and the Classe 100X send only the Low stream: nothing to choose. */
static void no_view(void)
{
    advertised(0, 0);
    call("GET", API MAINTENANCE, "", "409", "{\"ok\":false,\"error\":\"video_resolution_unsupported\"}");
    call("POST", API MAINTENANCE, "{\"live_high\":true,\"ring_high\":true}", "409",
         "\"error\":\"video_resolution_unsupported\"");
    call("POST", API MAINTENANCE, "{\"live_high\":false}", "409", "\"error\":\"video_resolution_unsupported\"");
    assert(runtime->agent_write_count == 0);
}

int main(int argc, char **argv)
{
    char error[256] = "";
    /* config, then what this identity offers: Live view, Doorbell calls,
     * Camera quality (Low), device.camera high_res; each 0 or 1. */
    assert(argc == 6);
    assert(c300x_load_config(argv[1], &config, error, sizeof(error)));
    runtime = calloc(1, sizeof(*runtime));
    assert(runtime != NULL);
    runtime->config = &config;
    /* As the agent starts them: no maintenance job or display write runs. */
    c300x_http_maintenance_init(&runtime->maintenance, maintenance_record_write, runtime);
    c100x_display_init(&runtime->c100x_activation, &config);
    (void)c300x_openwebnet_async_init(&runtime->openwebnet, &runtime->request_queue);
    (void)c300x_video_control_init(&runtime->video_control, &runtime->request_queue);

    int live = atoi(argv[2]), ring = atoi(argv[3]);
    offers_low = atoi(argv[4]);
    camera_switchable = atoi(argv[5]);
    if (live && ring) both_views(argv[1]);
    else if (live) live_view_only(argv[1]);
    else if (!ring) no_view();
    else assert(!"Doorbell calls without Live view is no station");
    return 0;
}
