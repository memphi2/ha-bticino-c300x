#ifndef C300X_INTERCOM_CALL_H
#define C300X_INTERCOM_CALL_H

#include <stddef.h>

/* One intercom call of the station at a time, between indoor units: followed
 * from the bus frames and the station's call state, reported as
 * intercom.call. It is no door call: it never enters the call table.
 *
 * Call kinds: 6 internal (general with target 4), 7 external, 14
 * pager; the media type is always 2 (audio). Kind 15 is the app's home call.
 * Incoming, on the OPEN channel:  *8*1#<kind>#2#<placeholder>*<own|4>##,
 * 125 is the placeholder for 6/7, 21 for pager. A directed call must name
 * the exact known own where; only general (6) and pager (14) target 4.
 * The caller is in *8*9#<kind>#2*<caller>[#2]##, up to 10 s later.
 * Outgoing: the display's *8*1#<kind>#2#<own>*<target>## on the aswm channel
 * (the station's own frames come there too), then the station's call state 5; without
 * that frame state 5 alone starts it. A station whose own where is the
 * placeholder (125, address 25) reads the direction from its call state:
 * 5 calling, 1 or 2 ringing here; a start frame before it waits for it.
 * Two stations at one address (both ring for the door) call each other with
 * *8*1#6#2#<own>*<own>##: the caller has it on aswm only and then state 5,
 * the called station on aswm and OPEN with state 1. The answer frame of the
 * other station names the own where then.
 * Answer: *8*2#<kind>#<mt>*<where>## or call state 6. End: *8*3#<kind>#..
 * or the station idle after it was not. A unit on the public riser (an
 * external intercom) has the where 1N#2; the peer keeps the #2.
 * An external call (7) that no apartment interface takes within 220 ms
 * the station places as an internal one (6): its answer and end say kind 6. */
#define C300X_INTERCOM_WHERE_LEN 24
/* The capability: the calls are followed (supported), and the station calls
 * an internal unit (call), an external one (call_external), every unit
 * (call_general, call_pager) and ends its live intercom call (hangup) on
 * request (http_intercom.c, http_intercom_hangup.c). */
#define C300X_INTERCOM_CAPABILITY \
    "\"intercom_calls\":{\"supported\":true,\"call\":true,\"call_external\":true,\"call_general\":true," \
    "\"call_peer_kind\":true,\"call_pager\":true,\"hangup\":true,\"hangup_instance\":true}"
/* A start frame that waits for the call state is dropped after this long. */
#define C300X_INTERCOM_HOLD_MS 5000
/* A lost end: no frame and no call state for this long ends the call. */
#define C300X_INTERCOM_RINGING_TIMEOUT_MS 90000
#define C300X_INTERCOM_ANSWERED_TIMEOUT_MS 1800000

enum c300x_intercom_phase {
    C300X_INTERCOM_NONE = 0,
    C300X_INTERCOM_RINGING,
    C300X_INTERCOM_ANSWERED,
    C300X_INTERCOM_ENDED,
};

/* type and data_json of one event to send; data_json is a JSON object. */
typedef void (*c300x_intercom_emit_fn)(void *context, const char *type, const char *data_json);

struct c300x_intercom {
    enum c300x_intercom_phase phase;
    int outgoing;
    int answered;       /* it was answered, also once it ended */
    const char *kind;   /* internal, external, general, pager; NULL while not known */
    /* external: the call was placed as an external one and ran as an
     * internal one (no apartment interface took it); else NULL. */
    const char *requested_kind;
    const char *reason; /* ended: end_frame, station_idle, timeout */
    char peer[C300X_INTERCOM_WHERE_LEN]; /* empty while not known */
    unsigned long seq;  /* one-based since the agent started */
    const char *boot_id; /* owned by the call hub for the lifetime of the tracker */
    char id[32];        /* agent boot id and intercom sequence, not a door call */
    long long started_ms;
    long long updated_ms;
    int station_code;   /* the last call state, -1 before the first */
    int station_busy;   /* the station reported a call state other than idle during this call */
    /* What the last intercom.call said: the same is not sent twice. */
    enum c300x_intercom_phase sent_phase;
    const char *sent_kind;
    char sent_peer[C300X_INTERCOM_WHERE_LEN];
    /* A held start names an outgoing call; only a fresh matching OPEN
     * destination can also identify an incoming call. */
    const char *held_kind;
    char held_target[C300X_INTERCOM_WHERE_LEN];
    long long held_open_until_ms;
    long long held_ms;
    c300x_intercom_emit_fn emit;
    void *context;
};

void c300x_intercom_init(struct c300x_intercom *intercom, const char *boot_id, c300x_intercom_emit_fn emit, void *context);
/* 1 for a frame that can start an intercom call (*8*1# with kind 6, 7 or 14). */
int c300x_intercom_start_frame(const char *frame);
/* A bus frame. gui: it came on the aswm channel, where only the display's
 * start of an outgoing call counts. own: the station's own where, NULL or
 * empty while not known (no outgoing call is read from a frame then). */
void c300x_intercom_frame(struct c300x_intercom *intercom, const char *frame, int gui, const char *own,
                          long long now);
/* The station's call state (*#8**35), repeats ignored. */
void c300x_intercom_station(struct c300x_intercom *intercom, int code, long long now);
void c300x_intercom_tick(struct c300x_intercom *intercom, long long now);
/* -1 while no call needs a timer. */
int c300x_intercom_timeout_ms(const struct c300x_intercom *intercom, long long now);
/* The live call, else the last one, else null. */
int c300x_intercom_json(const struct c300x_intercom *intercom, long long now, char *out, size_t out_len);

#endif
