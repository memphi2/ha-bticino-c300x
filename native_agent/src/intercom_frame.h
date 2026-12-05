#ifndef C300X_INTERCOM_FRAME_H
#define C300X_INTERCOM_FRAME_H

#include "intercom_call.h"

/* One intercom bus frame: *8*<what>#<kind>#<mode>[#<head>]*<tail>##. */
struct c300x_intercom_bus_frame {
    int what;
    int kind;
    int mode;
    char head[C300X_INTERCOM_WHERE_LEN]; /* empty: the frame has none */
    /* A unit's where as the bus names it: 1N, or 1N#2 for a unit on the
     * public riser (an external intercom, behind an apartment interface). */
    char tail[C300X_INTERCOM_WHERE_LEN];
};

/* 1 for a well-formed frame of that shape, and nothing else. */
int c300x_intercom_parse(const char *text, struct c300x_intercom_bus_frame *frame);
/* 1 for kind 6 (internal, general), 7 (external) or 14 (pager). */
int c300x_intercom_bus_kind(int kind);
/* 1 when the head is the where bt_vct puts in front of an incoming start
 * frame: 125 for kinds 6 and 7, 21 for the others. */
int c300x_intercom_placeholder(const struct c300x_intercom_bus_frame *frame);

#endif
