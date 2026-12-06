/* Script the bus reply while the real request worker and HTTP loop take turns. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#include "../src/http_calls.h"
#include "../src/openwebnet_async.h"

#define CALLS "/api/v1/calls"
#define QUERY "*#8**35##"

static struct c300x_config config;
static struct c300x_call_hub hub;
static struct c300x_openwebnet_async bus;
static struct c300x_request_queue queue;
static struct c300x_call_routes routes = {.hub = &hub, .openwebnet = &bus};
static int replies[2], expected_fd, status, station_events, intercom_events;
static char body[4096];

void __wrap_c300x_openwebnet_execute(struct c300x_openwebnet_call *call)
{
    assert(call->kind == C300X_OPENWEBNET_SEND);
    ssize_t n = read(replies[0], call->reply, sizeof(call->reply));
    assert(n > 0 && call->reply[n - 1] == '\0');
    call->ok = 1;
}

void __wrap_c300x_http_send_json(int fd, int code, const char *reason, const char *json)
{
    (void)reason;
    assert(fd == expected_fd && status == 0 && strlen(json) < sizeof(body));
    status = code;
    strcpy(body, json);
}

static void emit(void *context, const char *type, const char *json)
{
    (void)context;
    (void)json;
    station_events += !strcmp(type, "station.call_state");
    intercom_events += !strcmp(type, "intercom.call");
}

/* Zero means that the worker deferred the response. */
static int dispatch(int fd, const char *method, const char *path)
{
    struct request req = {0};
    snprintf(req.method, sizeof(req.method), "%s", method);
    snprintf(req.path, sizeof(req.path), "%s", path);
    expected_fd = fd;
    status = 0;
    body[0] = '\0';
    c300x_openwebnet_async_begin(&bus, fd);
    assert(c300x_http_calls_route(fd, &routes, &req));
    assert(c300x_openwebnet_async_refusal(&bus) == NULL);
    assert((status == 0) == c300x_openwebnet_async_deferred(&bus));
    c300x_openwebnet_async_end(&bus, !status);
    return status;
}

static void finish(const char *command, const char *reply)
{
    struct pollfd wake;
    size_t n = strlen(reply) + 1;
    assert(bus.worker.running && !strcmp(bus.job.first, command));
    c300x_openwebnet_async_prepare(&bus, &wake);
    assert(write(replies[1], reply, n) == (ssize_t)n);
    assert(poll(&wake, 1, 2000) == 1);
    c300x_openwebnet_async_tick(&bus, &wake);
}

static void initial_state(int newer_idle)
{
    assert(dispatch(11, "GET", CALLS) == 0);
    if (newer_idle) c300x_call_hub_frame(&hub, "*#8**35*0*0*0##");
    finish(QUERY, "*#8**35*5*0*0##");
    assert(dispatch(11, "GET", CALLS) == 200);
    assert(strstr(body, "\"current_call_id\":null") && strstr(body, "\"calls\":[]"));
    if (newer_idle) {
        assert(strstr(body, "\"state\":\"idle\"") && strstr(body, "\"intercom\":null"));
        assert(!c300x_call_hub_busy(&hub) && intercom_events == 0);
    } else {
        assert(strstr(body, "\"state\":\"calling\""));
        assert(strstr(body, "\"intercom\":{\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":null"));
        assert(strstr(body, "\"peer\":null,\"call_seq\":1") && c300x_call_hub_busy(&hub));
        c300x_call_hub_frame(&hub, "*#8**35*5*0*0##");
        assert(intercom_events == 1);
    }
    assert(dispatch(12, "GET", CALLS) == 200 && station_events == 1);
    if (!newer_idle) {
        c300x_call_hub_frame(&hub, "*#8**35*0*0*0##");
        assert(dispatch(12, "GET", CALLS) == 200 && strstr(body, "\"reason\":\"station_idle\""));
        assert(!c300x_call_hub_busy(&hub) && intercom_events == 2);
    }
}

int main(int argc, char **argv)
{
    assert(argc == 2 && pipe(replies) == 0);
    c300x_call_hub_init(&hub, &config, emit, NULL);
    hub.units.loaded = 1;
    assert(c300x_openwebnet_async_init(&bus, &queue));
    if (!strcmp(argv[1], "initial_calling")) initial_state(0);
    else if (!strcmp(argv[1], "newer_idle")) initial_state(1);
    else assert(0);
    assert(!bus.worker.running && bus.worker.owner_fd == C300X_REQUEST_WORKER_FREE && !queue.count);
    c300x_openwebnet_async_close(&bus);
    close(replies[0]);
    close(replies[1]);
    return 0;
}
