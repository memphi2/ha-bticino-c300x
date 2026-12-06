/* Script the bus reply while the real request worker and HTTP loop take turns. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#include "../src/http_calls.h"
#include "../src/openwebnet_async.h"

#define CALLS "/api/v1/calls"
#define START "/api/v1/intercom/actions/call"
#define QUERY "*#8**35##"
#define HANGUP "/api/v1/intercom/actions/hangup"
#define EXTERNAL_END "*8*3#7#2*411##"
#define PAGER_END "*8*3#14#2*411##"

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

int __wrap_c300x_station_own_where(const char *path, char *out, size_t len)
{
    (void)path;
    return snprintf(out, len, "11") == 2 && len > 2;
}

int __wrap_c300x_inventory_has(const char *kind)
{
    return !strcmp(kind, "general_intercom");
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
    if (!strcmp(path, START)) snprintf(req.body, sizeof(req.body), "{\"kind\":\"general\"}");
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

static void replace_with_pager(void)
{
    c300x_call_hub_frame(&hub, EXTERNAL_END);
    c300x_call_hub_frame(&hub, "*8*1#14#2#21*4##");
    assert(!strcmp(hub.intercom.kind, "pager"));
}

static void foreign_open_does_not_grant_hangup(void)
{
    c300x_call_hub_frame(&hub, "*8*1#7#2#125*13##");
    c300x_call_hub_frame(&hub, "*8*9#7#2*14##");
    assert(!intercom_events && !c300x_call_hub_busy(&hub));
    assert(dispatch(11, "POST", HANGUP) == 409 && strstr(body, "no_intercom_call"));
    assert(!bus.worker.running);
}

static void end_pager(int fd)
{
    assert(dispatch(fd, "POST", HANGUP) == 0);
    finish(PAGER_END, "*#*1##");
    assert(dispatch(fd, "POST", HANGUP) == 200 && strstr(body, "\"kind\":\"pager\""));
}

static void hangup_overlap(int nack)
{
    c300x_call_hub_frame(&hub, "*8*1#7#2#125*11##");
    assert(dispatch(11, "POST", HANGUP) == 0);
    replace_with_pager();
    int second = dispatch(12, "POST", HANGUP);
    int busy = second == 502 && strstr(body, "\"error\":\"openwebnet_busy\"");
    finish(EXTERNAL_END, nack ? "*#*0##" : "*#*1##");
    /* No revalidation or second bus job: the first result belongs to fd 11. */
    assert(dispatch(11, "POST", HANGUP) == (nack ? 502 : 200));
    assert(strstr(body, nack ? "\"error\":\"command_refused\"" : "\"kind\":\"external\""));
    assert(busy && !queue.count && !bus.result_count);
    end_pager(12);
}

static void hangup_abandoned(void)
{
    c300x_call_hub_frame(&hub, "*8*1#7#2#125*11##");
    assert(dispatch(11, "POST", HANGUP) == 0);
    c300x_openwebnet_async_abandon(&bus, 11);
    replace_with_pager();
    /* Same fd number, different request. Do not retain it until the old ACK. */
    assert(dispatch(11, "POST", HANGUP) == 502 && strstr(body, "openwebnet_busy"));
    finish(EXTERNAL_END, "*#*1##");
    assert(!bus.result_count);
    end_pager(11);
}

static void hangup_behind_waiter(void)
{
    /* Worker is free, but an older request is next. Hangup must neither
     * overtake that request nor wait to end whichever call is live later. */
    assert(c300x_request_queue_add(&queue, &bus.worker, 12));
    c300x_call_hub_frame(&hub, "*8*1#14#2#21*4##");
    assert(dispatch(11, "POST", HANGUP) == 502 && strstr(body, "openwebnet_busy"));
    assert(queue.count == 1 && c300x_request_queue_remove(&queue, &bus.worker, 12));
    end_pager(11);
}

static void hangup_during_start(void)
{
    const char *start = "*8*1#6#2#11*4##";
    assert(dispatch(11, "POST", START) == 0);
    finish(QUERY, "*#8**35*0*0*0##");
    assert(dispatch(11, "POST", START) == 0);
    c300x_call_hub_gui_frame(&hub, start);
    assert(dispatch(12, "POST", HANGUP) == 502 && strstr(body, "openwebnet_busy"));
    finish(start, "*#*1##");
    assert(dispatch(11, "POST", START) == 200 && strstr(body, "\"kind\":\"general\",\"peer\":null"));
}

static void hangup_door_priority(void)
{
    char event[256];
    c300x_call_hub_frame(&hub, "*#8**35*5*0*0##");
    assert(dispatch(11, "POST", HANGUP) == 0);
    assert(dispatch(11, "POST", HANGUP) == 0); /* same request offered again, no ACK yet */
    assert(dispatch(12, "POST", HANGUP) == 502 && strstr(body, "openwebnet_busy"));
    c300x_call_hub_event(&hub, "doorbell.pressed", "{}", event, sizeof(event));
    assert(dispatch(12, "POST", HANGUP) == 409 && strstr(body, "station_busy"));
    finish("*8*3#6#2*411##", "*#*1##");
    assert(dispatch(11, "POST", HANGUP) == 200 && strstr(body, "\"kind\":null"));
    assert(dispatch(12, "POST", HANGUP) == 409 && strstr(body, "station_busy"));
}

int main(int argc, char **argv)
{
    assert(argc == 2 && pipe(replies) == 0);
    c300x_call_hub_init(&hub, &config, emit, NULL);
    hub.units.loaded = 1;
    assert(c300x_openwebnet_async_init(&bus, &queue));
    if (!strcmp(argv[1], "initial_calling")) initial_state(0);
    else if (!strcmp(argv[1], "newer_idle")) initial_state(1);
    else if (!strcmp(argv[1], "hangup_overlap_ack")) hangup_overlap(0);
    else if (!strcmp(argv[1], "hangup_overlap_nack")) hangup_overlap(1);
    else if (!strcmp(argv[1], "hangup_abandoned")) hangup_abandoned();
    else if (!strcmp(argv[1], "hangup_behind_waiter")) hangup_behind_waiter();
    else if (!strcmp(argv[1], "hangup_during_start")) hangup_during_start();
    else if (!strcmp(argv[1], "hangup_door_priority")) hangup_door_priority();
    else if (!strcmp(argv[1], "foreign_open_does_not_grant_hangup")) foreign_open_does_not_grant_hangup();
    else assert(0);
    assert(!bus.worker.running && bus.worker.owner_fd == C300X_REQUEST_WORKER_FREE && !queue.count);
    c300x_openwebnet_async_close(&bus);
    close(replies[0]);
    close(replies[1]);
    return 0;
}
