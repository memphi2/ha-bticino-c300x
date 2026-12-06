#include "intercom_address.h"

#include <stdio.h>
#include <string.h>

int c300x_intercom_peer_valid(const char *peer)
{
    size_t n = strspn(peer, "0123456789");
    return n >= 2 && n <= 3 && peer[0] == '1' && (!peer[n] || !strcmp(peer + n, "#2"));
}

int c300x_intercom_kind_number(const char *kind)
{
    return kind && !strcmp(kind, "external") ? 7 : kind && !strcmp(kind, "pager") ? 14 : 6;
}

const char *c300x_intercom_call_kind(const struct c300x_intercom_bus_frame *frame)
{
    if (frame->kind == 7) return "external";
    if (frame->kind == 14) return "pager";
    return !strcmp(frame->tail, "4") ? "general" : "internal";
}

int c300x_intercom_incoming_target(const struct c300x_intercom_bus_frame *frame, const char *own)
{
    int mine = own && own[0] && !strcmp(frame->tail, own);

    /* A station at the same address puts its where, the own one, in front. */
    if (mine && !strcmp(frame->head, own)) return 1;
    if (!c300x_intercom_placeholder(frame)) return 0;
    if (!strcmp(frame->tail, "4")) return frame->kind == 6 || frame->kind == 14;
    return mine;
}

int c300x_intercom_own_start(const struct c300x_intercom_bus_frame *frame, const char *own, int gui)
{
    if (!own || !own[0] || strcmp(frame->head, own)) return 0;
    /* The caller sees its start on aswm only; the called station on both. */
    if (!strcmp(frame->tail, own)) return gui ? -1 : 0;
    return c300x_intercom_placeholder(frame) ? -1 : 1;
}

const char *c300x_intercom_end_frame(const struct c300x_intercom *call, const char *own, char *out, size_t size)
{
    /* An external call placed as internal still ends with kind 7, as on the
     * display. A call known only from the station state ends with kind 6. */
    const char *kind = call->requested_kind ? call->requested_kind : call->kind;
    snprintf(out, size, "*8*3#%d#2*4%s##", c300x_intercom_kind_number(kind), own);
    return kind;
}
