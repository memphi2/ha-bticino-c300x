#include "http_intercom.h"

#include <stdio.h>
#include <string.h>

#include "c300x_agent.h"
#include "http_util.h"
#include "json_util.h"
#include "openwebnet_async.h"
#include "station_archive.h"
#include "string_util.h"
#include "time_util.h"

static void refuse(int client_fd, int status, const char *reason, const char *error)
{
    char body[96];

    snprintf(body, sizeof(body), "{\"ok\":false,\"error\":\"%s\"}\n", error);
    c300x_http_send_json(client_fd, status, reason, body);
}

/* The kind the call started with: what ends it, as the station's display
 * does. An external call that ran as an internal one (no apartment interface
 * took it; the tracker reports it internal with requested_kind external) is
 * ended with kind 7 too, the display's frame (owner's decision 2026-12-05;
 * the other unit may ring on until its own timeout, as after the display's
 * hang-up). */
static const char *started_kind(const struct c300x_intercom *call)
{
    return call->requested_kind != NULL ? call->requested_kind : call->kind;
}

/* 7 external, 14 pager, else 6 (internal, general, or a call the station
 * placed without the display's frame). */
static int bus_kind(const char *kind)
{
    if (kind != NULL && strcmp(kind, "external") == 0) return 7;
    if (kind != NULL && strcmp(kind, "pager") == 0) return 14;
    return 6;
}

static void send_hangup(int client_fd, const struct c300x_call_hub *hub, const char *frame,
                        struct c300x_openwebnet_scope scope)
{
    char reply[C300X_MAX_FRAME_LEN], error[C300X_MAX_ERROR_LEN];
    char error_json[C300X_JSON_QUOTED_LEN(C300X_MAX_ERROR_LEN)], body[sizeof(error_json) + 32];

    if (!c300x_openwebnet_send_scoped(hub->config, scope, frame, reply, sizeof(reply), error, sizeof(error))) {
        if (c300x_openwebnet_deferred()) {
            return;
        }
        if (!strcmp(error, "call_not_current")) {
            refuse(client_fd, 409, "Conflict", "call_not_current");
            return;
        }
    } else {
        c300x_copy_string(error, sizeof(error), strcmp(reply, "*#*1##") == 0 ? "" : "command_refused");
    }
    if (error[0] != '\0') {
        snprintf(body, sizeof(body), "{\"ok\":false,\"error\":%s}\n",
                 c300x_json_string(error, error_json, sizeof(error_json)));
        c300x_http_send_json(client_fd, 502, "Bad Gateway", body);
        return;
    }
    const char *kind = hub->intercom_kind;
    snprintf(body, sizeof(body), "{\"ok\":true,\"kind\":%s%s%s}\n", kind ? "\"" : "", kind ? kind : "null",
             kind ? "\"" : "");
    c300x_http_send_json(client_fd, 200, "OK", body);
}

void c300x_http_intercom_hangup(int client_fd, const struct c300x_call_routes *routes, const char *id)
{
    struct c300x_call_hub *hub = routes->hub;
    const struct c300x_openwebnet_async *bus = routes->openwebnet;
    char own[C300X_UNIT_WHERE_LEN], frame[sizeof(hub->intercom_frame)];

    struct c300x_openwebnet_scope scope = {0};
    /* The worker retains this request's only command until completion or abandonment. */
    if (bus && c300x_openwebnet_async_owns(bus)) {
        send_hangup(client_fd, hub, bus->job.first, bus->job.scope);
        return;
    }
    /* The tracker's and the call table's timeouts first. */
    (void)c300x_call_hub_busy(hub);
    if (id && (!id[0] || strcmp(id, hub->intercom.id))) {
        refuse(client_fd, 409, "Conflict", "call_not_current");
        return;
    }
    if (hub->intercom.phase != C300X_INTERCOM_RINGING && hub->intercom.phase != C300X_INTERCOM_ANSWERED) {
        refuse(client_fd, 409, "Conflict", "no_intercom_call");
        return;
    }
    /* Ends an intercom call only: never a door ring or a view. */
    if (c300x_calls_current(&hub->calls) != NULL) {
        refuse(client_fd, 409, "Conflict", "station_busy");
        return;
    }
    /* The end frame has no call ID. Do not queue it for a later call or
     * replace an in-flight command's kind while its reply is pending. */
    if (bus && (c300x_request_worker_owned_by_other(&bus->worker, client_fd)
                || c300x_request_queue_first(bus->worker.queue, &bus->worker) >= 0)) {
        refuse(client_fd, 502, "Bad Gateway", "openwebnet_busy");
        return;
    }
    if (!c300x_station_own_where(C300X_CONF_XML_PATH, own, sizeof(own)) || strlen(own) > 4
        || strspn(own, "0123456789") != strlen(own)) {
        refuse(client_fd, 503, "Service Unavailable", "own_where_unknown");
        return;
    }
    hub->intercom_kind = started_kind(&hub->intercom);
    snprintf(frame, sizeof(frame), "*8*3#%d#2*4%s##", bus_kind(hub->intercom_kind), own);
    if (id) {
        long long now = c300x_monotonic_ms();
        scope = (struct c300x_openwebnet_scope){&hub->hangup_guard, hub->intercom.seq};
        c300x_openwebnet_guard_set(&hub->hangup_guard, scope.generation,
                                   now + c300x_intercom_timeout_ms(&hub->intercom, now));
    }
    send_hangup(client_fd, hub, frame, scope);
}
