#include "intercom_address.h"

#include <stdio.h>
#include <string.h>

const char *c300x_intercom_call_kind(const struct c300x_intercom_bus_frame *frame)
{
    if (frame->kind == 7) return "external";
    if (frame->kind == 14) return "pager";
    return !strcmp(frame->tail, "4") ? "general" : "internal";
}

int c300x_intercom_incoming_target(const struct c300x_intercom_bus_frame *frame, const char *own)
{
    if (!c300x_intercom_placeholder(frame)) return 0;
    if (!strcmp(frame->tail, "4")) return frame->kind == 6 || frame->kind == 14;
    return own && own[0] && !strcmp(frame->tail, own);
}

const char *c300x_intercom_end_frame(const struct c300x_intercom *call, const char *own, char *out, size_t size)
{
    /* An external call placed as internal still ends with kind 7, as on the
     * display. A call known only from the station state ends with kind 6. */
    const char *kind = call->requested_kind ? call->requested_kind : call->kind;
    int number = kind && !strcmp(kind, "external") ? 7 : kind && !strcmp(kind, "pager") ? 14 : 6;

    snprintf(out, size, "*8*3#%d#2*4%s##", number, own);
    return kind;
}
