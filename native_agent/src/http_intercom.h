#ifndef C300X_HTTP_INTERCOM_H
#define C300X_HTTP_INTERCOM_H

#include "http_calls.h"

/* POST /api/v1/intercom/actions/call {"peer":"<where>"}: the station calls
 * one of its internal (kind 6) or external (kind 7) intercom units as its
 * display does, with *8*1#<kind>#2#<own where>*<peer>## on the OpenWebNet
 * command port; peer is the unit's where as the archive names it (1N, or
 * 1N#2 on the public riser). {"kind":"general"} and {"kind":"pager"} call
 * every unit (kind 6 or 14, target 4; intercom_target.c). Talking happens at
 * the station. Zero when the request is not this route. */
int c300x_http_intercom_route(int client_fd, const struct c300x_call_routes *routes, const struct request *request);
/* POST /api/v1/intercom/actions/hangup: the station ends its live intercom
 * call with *8*3#<kind>#2*4<own where>##, as its display does
 * (http_intercom_hangup.c). Zero when the request is not this route. */
int c300x_http_intercom_hangup_route(int client_fd, const struct c300x_call_routes *routes,
                                     const struct request *request);

#endif
