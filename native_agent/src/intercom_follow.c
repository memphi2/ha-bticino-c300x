#include "intercom_address.h"

#include <string.h>

#include "string_util.h"

/* When bt_vct places an external request on the internal bus, 18#2
 * answers as 18. Do not equate these addresses on any other call. */
static int answers_peer(const char *target, const char *answer, int as_internal)
{
    if (as_internal && strchr(target, '#')) {
        size_t n = strlen(answer);
        return !strncmp(target, answer, n) && !strcmp(target + n, "#2");
    }
    return !strcmp(target, answer);
}

int c300x_intercom_accept_follow(struct c300x_intercom *call, const struct c300x_intercom_bus_frame *frame,
                                 const char *own)
{
    if ((frame->what != 2 && frame->what != 3) || frame->mode != 2 || !call->kind) return 0;
    int as_internal = call->outgoing && !call->answered && !strcmp(call->kind, "external") && frame->kind == 6;
    if (!as_internal && frame->kind != c300x_intercom_kind_number(call->kind)) return 0;

    if (frame->what == 3) {
        if (!own || !*own || frame->tail[0] != '4' || strcmp(frame->tail + 1, own)) return 0;
    } else {
        if (call->answered || !c300x_intercom_peer_valid(frame->tail)) return 0;
        if (!call->outgoing) {
            if (!own || strcmp(frame->tail, own)) return 0;
        } else if (call->peer[0]) {
            if (!answers_peer(call->peer, frame->tail, as_internal)) return 0;
        } else {
            /* Only a call to every unit can acquire its peer from the answer. */
            if (strcmp(call->kind, "general") && strcmp(call->kind, "pager")) return 0;
            c300x_copy_string(call->peer, sizeof(call->peer), frame->tail);
        }
    }
    if (as_internal) {
        call->requested_kind = call->kind;
        call->kind = "internal";
    }
    return 1;
}
