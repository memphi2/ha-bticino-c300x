#include "intercom_call.h"

#include <stdio.h>
#include <string.h>

#include "intercom_address.h"
#include "string_util.h"

static int live(const struct c300x_intercom *intercom)
{
    return intercom->phase == C300X_INTERCOM_RINGING || intercom->phase == C300X_INTERCOM_ANSWERED;
}

static const char *phase_name(enum c300x_intercom_phase phase)
{
    static const char *const names[] = {"none", "ringing", "answered", "ended"};
    return names[phase];
}

/* kind and peer are the agent's own words and bus digits. */
static int call_json(const struct c300x_intercom *intercom, char *out, size_t out_len, size_t *used)
{
    char kind[16] = "null", requested[16] = "null", peer[C300X_INTERCOM_WHERE_LEN + 2] = "null";

    if (intercom->kind != NULL) snprintf(kind, sizeof(kind), "\"%s\"", intercom->kind);
    if (intercom->requested_kind != NULL) snprintf(requested, sizeof(requested), "\"%s\"", intercom->requested_kind);
    if (intercom->peer[0] != '\0') snprintf(peer, sizeof(peer), "\"%s\"", intercom->peer);
    return c300x_appendf(out, out_len, used,
                         "{\"phase\":\"%s\",\"direction\":\"%s\",\"kind\":%s,\"requested_kind\":%s,\"peer\":%s,"
                         "\"call_seq\":%lu,\"intercom_call_id\":\"%s\",\"answered\":%s",
                         phase_name(intercom->phase), intercom->outgoing ? "outgoing" : "incoming", kind, requested,
                         peer, intercom->seq, intercom->id, intercom->answered ? "true" : "false");
}

/* intercom.call, unless the last one said the same. */
static void publish(struct c300x_intercom *intercom, long long now)
{
    char data[320];
    size_t used = 0;
    /* The phase as before: only the kind or the peer became known. */
    int update = intercom->phase == intercom->sent_phase;

    intercom->updated_ms = now;
    if (intercom->phase == intercom->sent_phase && intercom->kind == intercom->sent_kind
        && strcmp(intercom->peer, intercom->sent_peer) == 0) {
        return;
    }
    intercom->sent_phase = intercom->phase;
    intercom->sent_kind = intercom->kind;
    c300x_copy_string(intercom->sent_peer, sizeof(intercom->sent_peer), intercom->peer);
    if (intercom->emit == NULL || !call_json(intercom, data, sizeof(data), &used)) {
        return;
    }
    if (intercom->phase == C300X_INTERCOM_ENDED
        ? c300x_appendf(data, sizeof(data), &used, ",\"update\":false,\"reason\":\"%s\"}", intercom->reason)
        : c300x_appendf(data, sizeof(data), &used, ",\"update\":%s}", update ? "true" : "false")) {
        intercom->emit(intercom->context, "intercom.call", data);
    }
}

static void start(struct c300x_intercom *intercom, int outgoing, const char *kind, const char *peer, long long now)
{
    intercom->phase = C300X_INTERCOM_RINGING;
    intercom->outgoing = outgoing;
    intercom->kind = kind;
    intercom->requested_kind = NULL;
    intercom->reason = NULL;
    intercom->answered = 0;
    c300x_copy_string(intercom->peer, sizeof(intercom->peer), peer);
    intercom->seq++;
    snprintf(intercom->id, sizeof(intercom->id), "%s-%lu", intercom->boot_id, intercom->seq);
    intercom->started_ms = now;
    intercom->station_busy = intercom->station_code > 0;
    intercom->held_kind = NULL;
    intercom->sent_phase = C300X_INTERCOM_NONE;
    publish(intercom, now);
}

static void end(struct c300x_intercom *intercom, const char *reason, long long now)
{
    intercom->phase = C300X_INTERCOM_ENDED;
    intercom->reason = reason;
    publish(intercom, now);
}

void c300x_intercom_init(struct c300x_intercom *intercom, const char *boot_id, c300x_intercom_emit_fn emit, void *context)
{
    memset(intercom, 0, sizeof(*intercom));
    intercom->station_code = -1;
    intercom->boot_id = boot_id;
    intercom->emit = emit;
    intercom->context = context;
}

/* A call to every unit has no peer until one answers. */
static const char *target_peer(const char *target)
{
    return strcmp(target, "4") != 0 ? target : "";
}

/* The start frame: outgoing when this station's own where calls another.
 * At the own where 125 an incoming call to every unit reads the same: the
 * call state tells, and before it comes the frame waits for it. */
static void start_frame(struct c300x_intercom *intercom, const struct c300x_intercom_bus_frame *frame, int gui, const char *own,
                        long long now)
{
    int outgoing = own != NULL && own[0] != '\0' && strcmp(frame->head, own) == 0 && strcmp(frame->tail, own) != 0;
    const char *kind = c300x_intercom_call_kind(frame);
    int incoming = c300x_intercom_incoming_target(frame, own);
    int code = intercom->station_code;

    if (frame->mode != 2 || frame->head[0] == '\0') {
        return;
    }
    if (outgoing && code != 5 && c300x_intercom_placeholder(frame)) {
        outgoing = 0;
        if (code != 1 && code != 2 && !live(intercom)) {
            /* ASWM can name an outgoing call but cannot extend the incoming OPEN evidence. */
            if (!gui) {
                intercom->held_open_until_ms = incoming ? now + C300X_INTERCOM_HOLD_MS : 0;
            } else if (kind != intercom->held_kind || strcmp(frame->tail, intercom->held_target)) {
                intercom->held_open_until_ms = 0;
            }
            intercom->held_kind = kind;
            c300x_copy_string(intercom->held_target, sizeof(intercom->held_target), frame->tail);
            intercom->held_ms = now;
            return;
        }
    }
    if (!outgoing && (gui || !incoming)) {
        return;
    }
    if (!live(intercom)) {
        start(intercom, outgoing, kind, outgoing ? target_peer(frame->tail) : "", now);
    } else if (outgoing && intercom->outgoing && intercom->kind == NULL) {
        /* The call state came before the display's frame. */
        intercom->kind = kind;
        c300x_copy_string(intercom->peer, sizeof(intercom->peer), target_peer(frame->tail));
        publish(intercom, now);
    }
}

void c300x_intercom_frame(struct c300x_intercom *intercom, const char *text, int gui, const char *own,
                          long long now)
{
    struct c300x_intercom_bus_frame frame;

    if (intercom == NULL || !c300x_intercom_parse(text, &frame) || !c300x_intercom_bus_kind(frame.kind)) {
        return;
    }
    if (frame.what == 1) {
        start_frame(intercom, &frame, gui, own, now);
        return;
    }
    /* *8*80#6# and *8*3#6#2*4<own>## also go with every app call: without
     * a live intercom call they mean nothing. */
    if (gui || !live(intercom) || frame.head[0] != '\0') {
        return;
    }
    /* No apartment interface took the external call: bt_vct placed it as
     * an internal one, and its answer and end frames say kind 6. */
    if ((frame.what == 2 || frame.what == 3) && frame.kind == 6 && intercom->kind != NULL
        && strcmp(intercom->kind, "external") == 0) {
        intercom->requested_kind = intercom->kind;
        intercom->kind = "internal";
    }
    if (frame.what == 9 && !intercom->outgoing) {
        c300x_copy_string(intercom->peer, sizeof(intercom->peer), frame.tail);
        publish(intercom, now);
    } else if (frame.what == 2) {
        /* Its where is the unit that answered: the peer of an outgoing call
         * that named none. */
        if (intercom->outgoing && intercom->peer[0] == '\0') {
            c300x_copy_string(intercom->peer, sizeof(intercom->peer), frame.tail);
        }
        intercom->phase = C300X_INTERCOM_ANSWERED;
        intercom->answered = 1;
        publish(intercom, now);
    } else if (frame.what == 3) {
        end(intercom, "end_frame", now);
    }
}

void c300x_intercom_station(struct c300x_intercom *intercom, int code, long long now)
{
    const char *held;

    if (intercom == NULL || code == intercom->station_code) {
        return;
    }
    intercom->station_code = code;
    held = now - intercom->held_ms <= C300X_INTERCOM_HOLD_MS ? intercom->held_kind : NULL;
    intercom->held_kind = NULL;
    if (code > 0 && live(intercom)) {
        intercom->station_busy = 1;
    }
    if (code == 5 && !live(intercom)) {
        /* The station placed a call: the held frame names it, else none was seen. */
        start(intercom, 1, held, held != NULL ? target_peer(intercom->held_target) : "", now);
    } else if ((code == 1 || code == 2) && !live(intercom) && held != NULL
               && intercom->held_open_until_ms && now <= intercom->held_open_until_ms) {
        start(intercom, 0, held, "", now);
    } else if (code == 6 && intercom->phase == C300X_INTERCOM_RINGING && !intercom->outgoing) {
        /* This station answered. A calling station also reports 6 when its
         * user hangs up before an answer (5, 6, *8*3, 0 on a station): there
         * only the answer frame *8*2 counts. */
        intercom->phase = C300X_INTERCOM_ANSWERED;
        intercom->answered = 1;
        publish(intercom, now);
    } else if (code == 0 && live(intercom) && intercom->station_busy) {
        /* Idle before the call's first state ends nothing. */
        end(intercom, "station_idle", now);
    } else if (live(intercom)) {
        intercom->updated_ms = now;
    }
}

static long long deadline(const struct c300x_intercom *intercom)
{
    if (!live(intercom)) {
        return -1;
    }
    return intercom->updated_ms + (intercom->phase == C300X_INTERCOM_RINGING
        ? C300X_INTERCOM_RINGING_TIMEOUT_MS : C300X_INTERCOM_ANSWERED_TIMEOUT_MS);
}

void c300x_intercom_tick(struct c300x_intercom *intercom, long long now)
{
    long long due = deadline(intercom);

    if (due >= 0 && now >= due) {
        end(intercom, "timeout", now);
    }
}

int c300x_intercom_timeout_ms(const struct c300x_intercom *intercom, long long now)
{
    long long due = deadline(intercom);

    if (due < 0) {
        return -1;
    }
    return due <= now ? 0 : (int)(due - now);
}

int c300x_intercom_json(const struct c300x_intercom *intercom, long long now, char *out, size_t out_len)
{
    size_t used = 0;

    if (intercom->phase == C300X_INTERCOM_NONE) {
        return c300x_appendf(out, out_len, &used, "null");
    }
    return call_json(intercom, out, out_len, &used)
        && c300x_appendf(out, out_len, &used, ",\"reason\":%s%s%s,\"age_ms\":%lld}",
                         intercom->reason ? "\"" : "", intercom->reason ? intercom->reason : "null",
                         intercom->reason ? "\"" : "", now - intercom->started_ms);
}
