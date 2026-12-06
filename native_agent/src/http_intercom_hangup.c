#include "http_intercom.h"

#include <stdio.h>
#include <string.h>

#include "c300x_agent.h"
#include "http_util.h"
#include "intercom_address.h"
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

int c300x_http_intercom_command(int client_fd, const struct c300x_call_hub *hub, const char *frame,
                                struct c300x_openwebnet_scope scope, const char *revoked)
{
    char reply[C300X_MAX_FRAME_LEN], error[C300X_MAX_ERROR_LEN];
    char error_json[C300X_JSON_QUOTED_LEN(C300X_MAX_ERROR_LEN)], body[sizeof(error_json) + 32];

    if (!c300x_openwebnet_send_scoped(hub->config, scope, frame, reply, sizeof(reply), error, sizeof(error))) {
        if (c300x_openwebnet_deferred()) {
            return 0;
        }
        if (!strcmp(error, "call_not_current")) {
            refuse(client_fd, 409, "Conflict", revoked);
            return 0;
        }
    } else {
        c300x_copy_string(error, sizeof(error), strcmp(reply, "*#*1##") == 0 ? "" : "command_refused");
    }
    if (error[0] != '\0') {
        snprintf(body, sizeof(body), "{\"ok\":false,\"error\":%s}\n",
                 c300x_json_string(error, error_json, sizeof(error_json)));
        c300x_http_send_json(client_fd, 502, "Bad Gateway", body);
        return 0;
    }
    return 1;
}

static void send_hangup(int client_fd, const struct c300x_call_hub *hub, const char *frame,
                        struct c300x_openwebnet_scope scope)
{
    char body[96];
    if (!c300x_http_intercom_command(client_fd, hub, frame, scope, "call_not_current")) return;
    const char *kind = hub->intercom_kind;
    snprintf(body, sizeof(body), "{\"ok\":true,\"kind\":%s%s%s}\n", kind ? "\"" : "", kind ? kind : "null",
             kind ? "\"" : "");
    c300x_http_send_json(client_fd, 200, "OK", body);
}

void c300x_http_intercom_hangup(int client_fd, const struct c300x_call_routes *routes, const char *id)
{
    struct c300x_call_hub *hub = routes->hub;
    const struct c300x_openwebnet_async *bus = routes->openwebnet;
    char own[C300X_UNIT_WHERE_LEN], frame[C300X_INTERCOM_COMMAND_LEN];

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
    hub->intercom_kind = c300x_intercom_end_frame(&hub->intercom, own, frame, sizeof(frame));
    /* A manual request selects the current instance here, not after the handshake. */
    long long now = c300x_monotonic_ms();
    struct c300x_openwebnet_scope scope = {&hub->hangup_guard, hub->intercom.seq};
    c300x_openwebnet_guard_set(&hub->hangup_guard, scope.generation,
                               now + c300x_intercom_timeout_ms(&hub->intercom, now));
    send_hangup(client_fd, hub, frame, scope);
}
