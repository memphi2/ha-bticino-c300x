#include "intercom_call.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "string_util.h"

#define FRAME_LEN 64

struct frame {
    int what;
    int kind;
    int mode;
    char head[C300X_INTERCOM_WHERE_LEN]; /* empty: the frame has none */
    char tail[C300X_INTERCOM_WHERE_LEN];
};

/* A run of digits that fits out, at least one. */
static int take(const char **at, char *out, size_t out_len)
{
    size_t length = strspn(*at, "0123456789");

    if (length == 0 || length >= out_len) {
        return 0;
    }
    memcpy(out, *at, length);
    out[length] = '\0';
    *at += length;
    return 1;
}

static int take_number(const char **at, int *out)
{
    char text[4];

    if (!take(at, text, sizeof(text))) {
        return 0;
    }
    *out = atoi(text);
    return 1;
}

/* *8*<what>#<kind>#<mode>[#<where>]*<where>[#<interface>]## and nothing else. */
static int parse(const char *text, struct frame *frame)
{
    char interface[C300X_INTERCOM_WHERE_LEN];
    const char *at = text;

    memset(frame, 0, sizeof(*frame));
    if (text == NULL || strlen(text) >= FRAME_LEN || strncmp(at, "*8*", 3) != 0) {
        return 0;
    }
    at += 3;
    if (!take_number(&at, &frame->what) || *at != '#') return 0;
    at++;
    if (!take_number(&at, &frame->kind) || *at != '#') return 0;
    at++;
    if (!take_number(&at, &frame->mode)) return 0;
    if (*at == '#') {
        at++;
        if (!take(&at, frame->head, sizeof(frame->head))) return 0;
    }
    if (*at != '*') return 0;
    at++;
    if (!take(&at, frame->tail, sizeof(frame->tail))) return 0;
    if (at[0] == '#' && at[1] != '#') {
        /* Behind an apartment interface: the where is the unit's. */
        at++;
        if (!take(&at, interface, sizeof(interface))) return 0;
    }
    return strcmp(at, "##") == 0;
}

static int intercom_kind(int kind)
{
    return kind == 6 || kind == 7 || kind == 14;
}

int c300x_intercom_start_frame(const char *frame)
{
    return frame != NULL && (strncmp(frame, "*8*1#6#", 7) == 0 || strncmp(frame, "*8*1#7#", 7) == 0
        || strncmp(frame, "*8*1#14#", 8) == 0);
}

/* Target 4 calls every unit. */
static const char *kind_name(int kind, const char *target)
{
    if (kind == 7) return "external";
    if (kind == 14) return "pager";
    return strcmp(target, "4") == 0 ? "general" : "internal";
}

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
    char kind[16] = "null", peer[C300X_INTERCOM_WHERE_LEN + 2] = "null";

    if (intercom->kind != NULL) snprintf(kind, sizeof(kind), "\"%s\"", intercom->kind);
    if (intercom->peer[0] != '\0') snprintf(peer, sizeof(peer), "\"%s\"", intercom->peer);
    return c300x_appendf(out, out_len, used,
                         "{\"phase\":\"%s\",\"direction\":\"%s\",\"kind\":%s,\"peer\":%s,\"call_seq\":%lu,"
                         "\"answered\":%s",
                         phase_name(intercom->phase), intercom->outgoing ? "outgoing" : "incoming", kind, peer,
                         intercom->seq, intercom->answered ? "true" : "false");
}

/* intercom.call, unless the last one said the same. */
static void publish(struct c300x_intercom *intercom, long long now)
{
    char data[256];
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
    intercom->reason = NULL;
    intercom->answered = 0;
    c300x_copy_string(intercom->peer, sizeof(intercom->peer), peer);
    intercom->seq++;
    intercom->started_ms = now;
    intercom->station_busy = intercom->station_code > 0;
    intercom->sent_phase = C300X_INTERCOM_NONE;
    publish(intercom, now);
}

static void end(struct c300x_intercom *intercom, const char *reason, long long now)
{
    intercom->phase = C300X_INTERCOM_ENDED;
    intercom->reason = reason;
    publish(intercom, now);
}

void c300x_intercom_init(struct c300x_intercom *intercom, c300x_intercom_emit_fn emit, void *context)
{
    memset(intercom, 0, sizeof(*intercom));
    intercom->station_code = -1;
    intercom->emit = emit;
    intercom->context = context;
}

/* The start frame: outgoing when this station's own where calls another. */
static void start_frame(struct c300x_intercom *intercom, const struct frame *frame, int gui, const char *own,
                        long long now)
{
    int outgoing = own != NULL && own[0] != '\0' && strcmp(frame->head, own) == 0 && strcmp(frame->tail, own) != 0;
    const char *kind = kind_name(frame->kind, frame->tail);
    /* A call to every unit has no peer until one answers. */
    const char *peer = outgoing && strcmp(frame->tail, "4") != 0 ? frame->tail : "";

    if (frame->mode != 2 || frame->head[0] == '\0' || (gui && !outgoing)) {
        return;
    }
    if (!live(intercom)) {
        start(intercom, outgoing, kind, peer, now);
    } else if (outgoing && intercom->outgoing && intercom->kind == NULL) {
        /* The call state came before the display's frame. */
        intercom->kind = kind;
        c300x_copy_string(intercom->peer, sizeof(intercom->peer), peer);
        publish(intercom, now);
    }
}

void c300x_intercom_frame(struct c300x_intercom *intercom, const char *text, int gui, const char *own,
                          long long now)
{
    struct frame frame;

    if (intercom == NULL || !parse(text, &frame) || !intercom_kind(frame.kind)) {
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
    if (intercom == NULL || code == intercom->station_code) {
        return;
    }
    intercom->station_code = code;
    if (code > 0 && live(intercom)) {
        intercom->station_busy = 1;
    }
    if (code == 5 && !live(intercom)) {
        /* The station placed a call and the display's frame was not seen. */
        start(intercom, 1, NULL, "", now);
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
