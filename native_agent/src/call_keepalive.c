#include "call_keepalive.h"

#include <stdio.h>
#include <string.h>

#include "c300x_agent.h"
#include "station_state.h"
#include "string_util.h"

#define STATION_CONVERSATION 6

/* A ring call Home Assistant answered; what the table alone can tell. */
static int kept(const struct c300x_call *call)
{
    return !call->view && call->state == C300X_CALL_ANSWERED && call->answered_by != NULL
        && strcmp(call->answered_by, "ha") == 0;
}

/* The address a caller frame of the call's latest press named: digits and
 * '#', as the frame takes it. A defaulted or pending unit has none. */
static const char *proven_where(const struct c300x_call *call)
{
    const char *where = call->caller_where;

    if (!call->latest_press_identified || strcmp(call->attribution, "caller_frame") != 0
        || where[0] < '0' || where[0] > '9') {
        return NULL;
    }
    for (const char *at = where; *at != '\0'; at++) {
        if ((*at < '0' || *at > '9') && *at != '#') return NULL;
    }
    /* Another address than the frames before: no longer the unit the call was answered at. */
    return call->keep_where[0] == '\0' || strcmp(call->keep_where, where) == 0 ? where : NULL;
}

static long long next_due(const struct c300x_call *call)
{
    long long last_slot = call->answered_ms + C300X_CALL_KEEP_MAX_MS - C300X_CALL_KEEP_STATION_MS;
    long long last = call->keep_ms > 0 ? call->keep_ms : call->answered_ms;
    long long due = last + C300X_CALL_KEEP_CALL_MS;

    if (!kept(call) || last >= last_slot) return -1;
    return due < last_slot ? due : last_slot;
}

static int qualifies(const struct c300x_calls *calls, const struct c300x_call_media *media)
{
    return media->ring_leg && !media->ha_hangup && calls->station_state == STATION_CONVERSATION;
}

struct c300x_call *c300x_call_keepalive_take(struct c300x_calls *calls, const struct c300x_call_media *media,
                                             long long now, char *frame, size_t frame_len)
{
    for (int index = 0; index < C300X_MAX_CALLS; index++) {
        struct c300x_call *call = &calls->items[index];
        long long due = next_due(call);
        const char *where;

        if (due < 0 || now < due) continue;
        call->keep_ms = now;
        where = qualifies(calls, media) ? proven_where(call) : NULL;
        if (where == NULL || snprintf(frame, frame_len, "*8*67*%s##", where) >= (int)frame_len) continue;
        c300x_copy_string(call->keep_where, sizeof(call->keep_where), where);
        return call;
    }
    return NULL;
}

int c300x_call_keepalive_timeout_ms(const struct c300x_calls *calls, long long now)
{
    long long next = -1;

    for (int index = 0; index < C300X_MAX_CALLS; index++) {
        long long due = next_due(&calls->items[index]);
        if (due >= 0 && (next < 0 || due < next)) next = due;
    }
    if (next < 0) return -1;
    return next <= now ? 0 : (int)(next - now);
}

void c300x_call_keepalive_run(struct c300x_calls *calls, const struct c300x_call_media *media,
                              const struct c300x_config *config, long long now)
{
    char frame[C300X_CALL_KEEP_FRAME_LEN], reply[C300X_MAX_FRAME_LEN], error[C300X_MAX_ERROR_LEN];
    struct c300x_call *call;

    while ((call = c300x_call_keepalive_take(calls, media, now, frame, sizeof(frame))) != NULL) {
        if (config != NULL && c300x_openwebnet_send(config, frame, reply, sizeof(reply), error, sizeof(error))
            && strcmp(reply, "*#*1##") == 0) {
            call->keepalives++;
        } else {
            call->keepalive_errors++;
        }
    }
}
