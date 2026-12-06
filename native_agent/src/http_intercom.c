#include "http_intercom.h"

#include <stdio.h>
#include <string.h>

#include "c300x_agent.h"
#include "http_util.h"
#include "openwebnet_async.h"
#include "station_archive.h"
#include "intercom_target.h"
#include "station_state.h"
#include "string_util.h"
#include "time_util.h"

#define CALL_PATH "/api/v1/intercom/actions/call"
/* The station reports its call state 5 a moment after it took the command:
 * until then a second request would call again. */
#define SENT_GUARD_MS 5000

static void refuse(int client_fd, int status, const char *reason, const char *error)
{
    char body[96];

    snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"%s\"}\n", error);
    c300x_http_send_json(client_fd, status, reason, body);
}

/* The station's call state, asked now: -1 the request runs again or is
 * answered with the queue's refusal, -2 no answer, else the state. */
static int station_state(const struct c300x_config *config)
{
    char reply[C300X_MAX_FRAME_LEN], error[C300X_MAX_ERROR_LEN];
    int code;

    if (!c300x_openwebnet_send(config, "*#8**35##", reply, sizeof(reply), error, sizeof(error))) {
        return c300x_openwebnet_deferred() ? -1 : -2;
    }
    return c300x_station_state_parse(reply, &code) && code >= 0 ? code : -2;
}

static void send_call(int client_fd, struct c300x_call_hub *hub, const char *frame,
                      struct c300x_openwebnet_scope scope)
{
    char body[96];

    if (!c300x_http_intercom_command(client_fd, hub, frame, scope, "station_busy")) return;
    hub->intercom_sent_ms = c300x_monotonic_ms();
    /* kind and peer: the agent's own word and bus digits. */
    snprintf(body, sizeof(body), "{\"ok\":true,\"kind\":\"%s\",\"peer\":%s%s%s}\n", hub->intercom_kind,
             hub->intercom_peer[0] ? "\"" : "", hub->intercom_peer[0] ? hub->intercom_peer : "null",
             hub->intercom_peer[0] ? "\"" : "");
    c300x_http_send_json(client_fd, 200, "OK", body);
}

static int target_allowed(int fd, struct c300x_intercom_target *target)
{
    int status;
    const char *error = c300x_intercom_target_check(target, &status);
    if (error) refuse(fd, status, status == 409 ? "Conflict" : "Not Found", error);
    return !error;
}

int c300x_http_intercom_route(int client_fd, const struct c300x_call_routes *routes, const struct request *request)
{
    struct c300x_call_hub *hub = routes->hub;
    const struct c300x_openwebnet_async *bus = routes->openwebnet;
    int owns = bus && c300x_openwebnet_async_owns(bus);
    struct c300x_intercom_target target;
    char own[C300X_UNIT_WHERE_LEN], frame[C300X_INTERCOM_COMMAND_LEN];
    const char *refusal;
    long long now = c300x_monotonic_ms();
    int state;

    if (strcmp(request->path, CALL_PATH) != 0 || strcmp(request->method, "POST") != 0 || hub->config == NULL) {
        return 0;
    }
    /* The job owns the frame and grant, even if subsequently revoked. */
    if (owns && bus->job.scope.guard == &hub->dial_guard) {
        send_call(client_fd, hub, bus->job.first, bus->job.scope);
        return 1;
    }
    if ((refusal = c300x_intercom_target_parse(request->body, &target)) != NULL) {
        refuse(client_fd, 400, "Bad Request", refusal);
        return 1;
    }
    if (c300x_call_hub_busy(hub) || (hub->intercom_sent_ms != 0 && now - hub->intercom_sent_ms < SENT_GUARD_MS)) {
        refuse(client_fd, 409, "Conflict", "station_busy");
        return 1;
    }
    if (!c300x_station_own_where(C300X_CONF_XML_PATH, own, sizeof(own)) || strlen(own) > 4
        || strspn(own, "0123456789") != strlen(own)) {
        refuse(client_fd, 503, "Service Unavailable", "own_where_unknown");
        return 1;
    }
    if (!owns && !target_allowed(client_fd, &target)) return 1;
    state = station_state(hub->config);
    /* Only the newly admitted query can arm this grant. A queued request or
     * a continuation must never renew it after the loop observed activity. */
    if (!owns && (state == 0 || (bus && c300x_openwebnet_async_owns(bus))))
        c300x_openwebnet_guard_set(&hub->dial_guard, 1, 0);
    if (state == -1) {
        return 1;
    }
    if (state < 0) {
        refuse(client_fd, 503, "Service Unavailable", "station_state_unknown");
        return 1;
    }
    if (state != 0 || !hub->dial_guard.generation) {
        refuse(client_fd, 409, "Conflict", "station_busy");
        return 1;
    }
    /* The archive can change while the bus answers the idle query. */
    if (!target_allowed(client_fd, &target)) return 1;
    snprintf(frame, sizeof(frame), "*8*1#%d#2#%s*%s##", target.kind, own, target.where);
    hub->intercom_kind = target.name;
    c300x_copy_string(hub->intercom_peer, sizeof(hub->intercom_peer), strcmp(target.where, "4") ? target.where : "");
    struct c300x_openwebnet_scope scope = {&hub->dial_guard, 1};
    c300x_openwebnet_guard_set(&hub->dial_guard, 1, c300x_monotonic_ms() + hub->config->openwebnet_timeout_ms);
    send_call(client_fd, hub, frame, scope);
    return 1;
}
