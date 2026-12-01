/* The video-resolution route as the agent serves it: authorization, field
 * mapping, persistence and refusals, through the production dispatcher. */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../src/http.c"

#define API "Authorization: " "Bearer" " api-token\r\n"
#define MAINTENANCE "X-Bticino-C300X-Maintenance-Token: maintenance-token\r\n"

static struct c300x_config config;
static struct agent_runtime *runtime;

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
    close(pair[0]);
    ssize_t count = read(pair[1], response, sizeof(response) - 1);
    close(pair[1]);
    assert(count > 0);
    response[count] = '\0';
    if (strncmp(response + 9, status, strlen(status)) || strstr(response, expected) == NULL) {
        fprintf(stderr, "%s %s: expected %s %s, received %s\n", method, body, status, expected, response);
        assert(0);
    }
}

/* What a restarted agent would read from the saved file. */
static void stored(const char *path, int live, int ring)
{
    struct c300x_config loaded;
    char error[256] = "";
    assert(c300x_load_config(path, &loaded, error, sizeof(error)));
    assert(loaded.video_av_high_resolution == live && loaded.video_av_ring_high_resolution == ring);
}

int main(int argc, char **argv)
{
    char error[256] = "";
    assert(argc == 3);
    assert(c300x_load_config(argv[1], &config, error, sizeof(error)));
    runtime = calloc(1, sizeof(*runtime));
    assert(runtime != NULL);
    runtime->config = &config;
    /* As the agent starts them: no maintenance job or display write runs. */
    c300x_http_maintenance_init(&runtime->maintenance, maintenance_record_write, runtime);
    c100x_display_init(&runtime->c100x_activation, &config);

    if (strcmp(argv[2], "single") == 0) {
        /* A camera that sends only its Low stream: nothing to choose. */
        call("GET", API MAINTENANCE, "", "409", "\"error\":\"video_resolution_unsupported\"");
        call("POST", API MAINTENANCE, "{\"live_high\":true,\"ring_high\":true}", "409",
             "\"error\":\"video_resolution_unsupported\"");
        assert(runtime->agent_write_count == 0);
        return 0;
    }
    assert(strcmp(argv[2], "dual") == 0);

    /* Neither key: the API refuses; the API key alone: maintenance refuses. */
    call("GET", "", "", "401", "");
    call("POST", "", "{\"live_high\":false,\"ring_high\":false}", "401", "");
    call("GET", API, "", "403", "\"error\":\"maintenance_unauthorized\"");
    call("POST", API, "{\"live_high\":false,\"ring_high\":false}", "403", "\"error\":\"maintenance_unauthorized\"");
    call("POST", API "X-Bticino-C300X-Maintenance-Token: wrong\r\n",
         "{\"live_high\":false,\"ring_high\":false}", "403", "\"error\":\"maintenance_unauthorized\"");
    assert(config.video_av_high_resolution == 1 && config.video_av_ring_high_resolution == 1);
    stored(argv[1], 1, 1);

    call("GET", API MAINTENANCE, "", "200", "{\"ok\":true,\"live_high\":true,\"ring_high\":true}");

    /* Each field sets its own view, in the running agent and in the file. */
    call("POST", API MAINTENANCE, "{\"live_high\":false,\"ring_high\":true}", "200",
         "{\"ok\":true,\"live_high\":false,\"ring_high\":true}");
    assert(config.video_av_high_resolution == 0 && config.video_av_ring_high_resolution == 1);
    stored(argv[1], 0, 1);
    assert(runtime->agent_write_count == 1);
    call("POST", API MAINTENANCE, "{\"live_high\":true,\"ring_high\":false}", "200",
         "{\"ok\":true,\"live_high\":true,\"ring_high\":false}");
    assert(config.video_av_high_resolution == 1 && config.video_av_ring_high_resolution == 0);
    stored(argv[1], 1, 0);
    assert(runtime->agent_write_count == 2);
    call("GET", API MAINTENANCE, "", "200", "{\"ok\":true,\"live_high\":true,\"ring_high\":false}");

    /* The same values again: no write. */
    call("POST", API MAINTENANCE, "{\"live_high\":true,\"ring_high\":false}", "200", "\"ring_high\":false");
    assert(runtime->agent_write_count == 2);

    /* Both fields, both booleans; anything else changes nothing. */
    const char *bad[] = {
        "", "{}", "{\"live_high\":true}", "{\"ring_high\":true}",
        "{\"live_high\":\"low\",\"ring_high\":true}", "{\"live_high\":true,\"ring_high\":1}",
    };
    for (size_t i = 0; i < sizeof(bad) / sizeof(bad[0]); ++i)
        call("POST", API MAINTENANCE, bad[i], "400", "\"error\":\"invalid_video_resolution\"");
    assert(config.video_av_high_resolution == 1 && config.video_av_ring_high_resolution == 0);
    stored(argv[1], 1, 0);
    assert(runtime->agent_write_count == 2);

    call("PUT", API MAINTENANCE, "{\"live_high\":true,\"ring_high\":true}", "405", "method_not_allowed");

    /* Without video no view has a High picture to choose. */
    config.video_enabled = 0;
    call("GET", API MAINTENANCE, "", "409", "\"error\":\"video_resolution_unsupported\"");
    return 0;
}
