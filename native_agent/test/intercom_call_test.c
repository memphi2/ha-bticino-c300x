/* The intercom call tracker against the frame sequences of bt_vct and
 * bt_answering_machine (firmware analysis; the outgoing sequences were
 * recorded on a station at where 11 calling one at where 18, the
 * same-address ones on two stations at where 11). */
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "../src/intercom_address.h"
#include "../src/intercom_call.h"

#define MAX_EVENTS 16
#define OWN "11"

static struct c300x_intercom intercom;
static char events[MAX_EVENTS][320];
static int event_count;

static void emit(void *context, const char *type, const char *data)
{
    assert(context == &intercom && strcmp(type, "intercom.call") == 0 && event_count < MAX_EVENTS);
    snprintf(events[event_count++], sizeof(events[0]), "%s", data);
}

static void reset(void)
{
    event_count = 0;
    c300x_intercom_init(&intercom, "1234abcd", emit, &intercom);
}

static void bus(const char *frame, long long now) { c300x_intercom_frame(&intercom, frame, 0, OWN, now); }
static void gui(const char *frame, long long now) { c300x_intercom_frame(&intercom, frame, 1, OWN, now); }
static void state(int code, long long now) { c300x_intercom_station(&intercom, code, now); }

static void expect(int index, const char *data)
{
    char expected[320];
    unsigned long seq;
    const char *at = strstr(data, ",\"answered\":");
    assert(at && sscanf(strstr(data, "\"call_seq\":"), "\"call_seq\":%lu", &seq) == 1);
    snprintf(expected, sizeof(expected), "%.*s,\"intercom_call_id\":\"1234abcd-%lu\"%s", (int)(at - data), data, seq, at);
    if (index > event_count || strcmp(events[index - 1], expected) != 0) {
        fprintf(stderr, "event %d of %d: %s\nexpected: %s\n", index, event_count,
                index <= event_count ? events[index - 1] : "(none)", expected);
        assert(0);
    }
}

/* Station 12 calls this one; the caller frame comes two seconds later. */
static void incoming_internal_caller_late(void)
{
    reset();
    bus("*8*1#6#2#125*11##", 1000);
    expect(1, "{\"phase\":\"ringing\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":null,\"call_seq\":1,\"answered\":false,\"update\":false}");
    state(1, 1050);
    state(2, 1100);
    bus("*8*1#6#2#125*11##", 1200);
    assert(event_count == 1);
    bus("*8*9#6#2*12##", 3000);
    expect(2, "{\"phase\":\"ringing\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"12\",\"call_seq\":1,\"answered\":false,\"update\":true}");
    bus("*8*9#6#2*12##", 3100);
    assert(event_count == 2);
    /* Answered here: the call state and the answer frame, in either order, are one answer. */
    state(6, 8000);
    bus("*8*2#6#2*11##", 8010);
    expect(3, "{\"phase\":\"answered\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"12\",\"call_seq\":1,\"answered\":true,\"update\":false}");
    assert(event_count == 3);
    bus("*8*3#6#2*411##", 20000);
    state(0, 20050);
    expect(4, "{\"phase\":\"ended\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"12\",\"call_seq\":1,\"answered\":true,\"update\":false,"
              "\"reason\":\"end_frame\"}");
    assert(event_count == 4);
    /* A caller frame after the end names nothing. */
    bus("*8*9#6#2*13##", 20100);
    assert(event_count == 4);

    /* Behind an apartment interface the caller's where keeps its #2 (the
     * public riser), as the external unit's where in the archive; the answer first. */
    reset();
    bus("*8*1#7#2#125*11##", 0);
    state(1, 100);
    bus("*8*2#7#2*11##", 500);
    bus("*8*9#7#2*13#2##", 900);
    expect(1, "{\"phase\":\"ringing\",\"direction\":\"incoming\",\"kind\":\"external\",\"requested_kind\":null,\"peer\":null,\"call_seq\":1,\"answered\":false,\"update\":false}");
    expect(2, "{\"phase\":\"answered\",\"direction\":\"incoming\",\"kind\":\"external\",\"requested_kind\":null,\"peer\":null,\"call_seq\":1,\"answered\":true,\"update\":false}");
    expect(3, "{\"phase\":\"answered\",\"direction\":\"incoming\",\"kind\":\"external\",\"requested_kind\":null,\"peer\":\"13#2\",\"call_seq\":1,\"answered\":true,\"update\":true}");
    state(0, 1500);
    expect(4, "{\"phase\":\"ended\",\"direction\":\"incoming\",\"kind\":\"external\",\"requested_kind\":null,\"peer\":\"13#2\",\"call_seq\":1,\"answered\":true,\"update\":false,"
              "\"reason\":\"station_idle\"}");
}

/* A general call and a pager call ring every unit: target 4. */
static void incoming_general(void)
{
    reset();
    bus("*8*1#6#2#125*4##", 0);
    expect(1, "{\"phase\":\"ringing\",\"direction\":\"incoming\",\"kind\":\"general\",\"requested_kind\":null,\"peer\":null,\"call_seq\":1,\"answered\":false,\"update\":false}");
    bus("*8*9#6#2*13##", 400);
    expect(2, "{\"phase\":\"ringing\",\"direction\":\"incoming\",\"kind\":\"general\",\"requested_kind\":null,\"peer\":\"13\",\"call_seq\":1,\"answered\":false,\"update\":true}");
    bus("*8*3#6#2*411##", 30000);
    expect(3, "{\"phase\":\"ended\",\"direction\":\"incoming\",\"kind\":\"general\",\"requested_kind\":null,\"peer\":\"13\",\"call_seq\":1,\"answered\":false,\"update\":false,"
              "\"reason\":\"end_frame\"}");
    bus("*8*1#14#2#21*4##", 40000);
    expect(4, "{\"phase\":\"ringing\",\"direction\":\"incoming\",\"kind\":\"pager\",\"requested_kind\":null,\"peer\":null,\"call_seq\":2,\"answered\":false,\"update\":false}");
    state(0, 41000);
    assert(event_count == 4); /* idle before the call's own states ends nothing */
    state(1, 41100);
    state(0, 45000);
    expect(5, "{\"phase\":\"ended\",\"direction\":\"incoming\",\"kind\":\"pager\",\"requested_kind\":null,\"peer\":null,\"call_seq\":2,\"answered\":false,\"update\":false,"
              "\"reason\":\"station_idle\"}");
}

/* Another unit at this address answers: its answer frame, then the end. */
static void answered_elsewhere(void)
{
    reset();
    bus("*8*1#6#2#125*11##", 0);
    state(1, 20);
    state(2, 40);
    bus("*8*9#6#2*12##", 300);
    bus("*8*2#6#2*11##", 4000);
    bus("*8*3#6#2*411##", 4050);
    state(0, 4100);
    assert(event_count == 4);
    expect(3, "{\"phase\":\"answered\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"12\",\"call_seq\":1,\"answered\":true,\"update\":false}");
    expect(4, "{\"phase\":\"ended\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"12\",\"call_seq\":1,\"answered\":true,\"update\":false,"
              "\"reason\":\"end_frame\"}");
}

/* The display's frame on the aswm channel names kind and target. */
static void outgoing_with_gui_frame(void)
{
    reset();
    gui("*8*1#6#2#11*12##", 0);
    expect(1, "{\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"12\",\"call_seq\":1,\"answered\":false,\"update\":false}");
    state(5, 100);
    bus("*8*1#6#2#11*12##", 150); /* an echo on OPEN is the same call */
    assert(event_count == 1);
    bus("*8*2#6#2*12##", 6000);
    state(6, 6050);
    expect(2, "{\"phase\":\"answered\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"12\",\"call_seq\":1,\"answered\":true,\"update\":false}");
    state(0, 30000);
    bus("*8*3#6#2*411##", 30050);
    expect(3, "{\"phase\":\"ended\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"12\",\"call_seq\":1,\"answered\":true,\"update\":false,"
              "\"reason\":\"station_idle\"}");
    assert(event_count == 3);

    /* A general call has no peer until a unit answers; unanswered it never has one. */
    reset();
    gui("*8*1#6#2#11*4##", 0);
    expect(1, "{\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":\"general\",\"requested_kind\":null,\"peer\":null,\"call_seq\":1,\"answered\":false,\"update\":false}");
    state(5, 50);
    bus("*8*2#6#2*13##", 3000);
    expect(2, "{\"phase\":\"answered\",\"direction\":\"outgoing\",\"kind\":\"general\",\"requested_kind\":null,\"peer\":\"13\",\"call_seq\":1,\"answered\":true,\"update\":false}");
    state(0, 9000);
    gui("*8*1#14#2#11*4##", 10000);
    expect(4, "{\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":\"pager\",\"requested_kind\":null,\"peer\":null,\"call_seq\":2,\"answered\":false,\"update\":false}");
    gui("*8*1#7#2#11*15##", 10100); /* one call at a time */
    assert(event_count == 4);
    state(5, 10200);
    state(0, 40000);
    expect(5, "{\"phase\":\"ended\",\"direction\":\"outgoing\",\"kind\":\"pager\",\"requested_kind\":null,\"peer\":null,\"call_seq\":2,\"answered\":false,\"update\":false,"
              "\"reason\":\"station_idle\"}");

    /* The call state before the display's frame: the frame names the call. */
    reset();
    state(5, 0);
    gui("*8*1#7#2#11*15##", 30);
    assert(event_count == 2);
    expect(2, "{\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":\"external\",\"requested_kind\":null,\"peer\":\"15\",\"call_seq\":1,\"answered\":false,\"update\":true}");
}

/* Without the display's frame the call state alone shows the call. */
static void outgoing_without_gui_frame(void)
{
    reset();
    state(5, 0);
    expect(1, "{\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":null,\"requested_kind\":null,\"peer\":null,\"call_seq\":1,\"answered\":false,\"update\":false}");
    state(6, 5000);
    assert(event_count == 1);
    /* No start named a kind or a target. A shared-bus answer cannot do so. */
    bus("*8*2#6#2*12##", 5020);
    bus("*8*3#6#2*411##", 5040);
    assert(event_count == 1 && intercom.phase == C300X_INTERCOM_RINGING && !intercom.peer[0]);
    state(0, 9000);
    expect(2, "{\"phase\":\"ended\",\"direction\":\"outgoing\",\"kind\":null,\"requested_kind\":null,\"peer\":null,\"call_seq\":1,\"answered\":false,\"update\":false,"
              "\"reason\":\"station_idle\"}");
    /* Unanswered: 5, then idle. */
    state(5, 20000);
    state(0, 50000);
    assert(event_count == 4);
    expect(4, "{\"phase\":\"ended\",\"direction\":\"outgoing\",\"kind\":null,\"requested_kind\":null,\"peer\":null,\"call_seq\":2,\"answered\":false,\"update\":false,"
              "\"reason\":\"station_idle\"}");
}

/* Recorded on a station at where 11 calling the station at where 18
 * (2026-12-05): answered there, then a second call the caller ended before
 * an answer. The caller's own state goes to 6 in both; only the answered
 * call has the answer frame. */
static void outgoing_recorded(void)
{
    reset();
    gui("*8*80#6#2*11##", 0);
    gui("*8*1#6#2#11*18##", 1060);
    state(5, 1330);
    expect(1, "{\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"18\",\"call_seq\":1,\"answered\":false,\"update\":false}");
    gui("*8*2#6#2*18##", 6140);
    state(6, 6250);
    bus("*8*2#6#2*18##", 6290);
    expect(2, "{\"phase\":\"answered\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"18\",\"call_seq\":1,\"answered\":true,\"update\":false}");
    gui("*8*84*11##", 12980);
    gui("*8*85*11##", 13860);
    gui("*8*3#6#2*411##", 14360);
    bus("*8*3#6#2*411##", 14370);
    expect(3, "{\"phase\":\"ended\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"18\",\"call_seq\":1,\"answered\":true,\"update\":false,"
              "\"reason\":\"end_frame\"}");
    state(0, 14500);
    assert(event_count == 3);

    gui("*8*80#6#2*11##", 20920);
    gui("*8*1#6#2#11*18##", 24530);
    state(5, 24770);
    expect(4, "{\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"18\",\"call_seq\":2,\"answered\":false,\"update\":false}");
    gui("*8*84*11##", 26550);
    gui("*8*85*11##", 26840);
    state(6, 26850);
    assert(event_count == 4);
    gui("*8*3#6#2*411##", 27260);
    bus("*8*3#6#2*411##", 27270);
    expect(5, "{\"phase\":\"ended\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"18\",\"call_seq\":2,\"answered\":false,\"update\":false,"
              "\"reason\":\"end_frame\"}");
    state(0, 27390);
    assert(event_count == 5);
}

/* An external call (kind 7) to the unit at 18 on the public riser. Without
 * an apartment interface that takes it, bt_vct places it as an internal call
 * (kind 6): its answer and end frames say 6. With one, they say 7. */
static void outgoing_external(void)
{
    char json[320];

    reset();
    gui("*8*1#7#2#11*18#2##", 0);
    state(5, 200);
    expect(1, "{\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":\"external\",\"requested_kind\":null,\"peer\":\"18#2\",\"call_seq\":1,\"answered\":false,\"update\":false}");
    bus("*8*2#6#2*18##", 5000);
    expect(2, "{\"phase\":\"answered\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":\"external\",\"peer\":\"18#2\",\"call_seq\":1,\"answered\":true,\"update\":false}");
    bus("*8*2#6#2*18##", 5010);
    state(6, 5050);
    assert(event_count == 2);
    assert(c300x_intercom_json(&intercom, 6000, json, sizeof(json)));
    assert(strstr(json, "\"kind\":\"internal\",\"requested_kind\":\"external\",\"peer\":\"18#2\""));
    bus("*8*3#6#2*411##", 9000);
    expect(3, "{\"phase\":\"ended\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":\"external\",\"peer\":\"18#2\",\"call_seq\":1,\"answered\":true,\"update\":false,"
              "\"reason\":\"end_frame\"}");
    state(0, 9100);
    assert(event_count == 3);

    /* An archive without the level; the caller hangs up before an answer. */
    gui("*8*80#6#2*11##", 20000);
    gui("*8*1#7#2#11*18##", 21000);
    state(5, 21200);
    expect(4, "{\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":\"external\",\"requested_kind\":null,\"peer\":\"18\",\"call_seq\":2,\"answered\":false,\"update\":false}");
    gui("*8*84*11##", 23000);
    gui("*8*3#7#2*411##", 23100);
    state(6, 23200);
    bus("*8*3#6#2*411##", 23300);
    expect(5, "{\"phase\":\"ended\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":\"external\",\"peer\":\"18\",\"call_seq\":2,\"answered\":false,\"update\":false,"
              "\"reason\":\"end_frame\"}");
    state(0, 23400);
    assert(event_count == 5);

    /* An apartment interface took it: the call stays external. */
    gui("*8*1#7#2#11*18#2##", 30000);
    state(5, 30100);
    bus("*8*2#7#2*18#2##", 34000);
    expect(7, "{\"phase\":\"answered\",\"direction\":\"outgoing\",\"kind\":\"external\",\"requested_kind\":null,\"peer\":\"18#2\",\"call_seq\":3,\"answered\":true,\"update\":false}");
    bus("*8*3#7#2*411##", 40000);
    expect(8, "{\"phase\":\"ended\",\"direction\":\"outgoing\",\"kind\":\"external\",\"requested_kind\":null,\"peer\":\"18#2\",\"call_seq\":3,\"answered\":true,\"update\":false,"
              "\"reason\":\"end_frame\"}");

    /* A new call starts without the last one's request. */
    state(0, 40100);
    gui("*8*1#6#2#11*18##", 50000);
    bus("*8*2#6#2*18##", 52000);
    expect(10, "{\"phase\":\"answered\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"18\",\"call_seq\":4,\"answered\":true,\"update\":false}");
}

/* Frames that go with every app, SIP and Home Assistant call, the home call
 * (kind 15) and door frames: no intercom call. */
static void no_intercom_call(void)
{
    static const char *const frames[] = {
        "*8*80#6#2*11##", "*8*3#6#2*411##", "*8*2#6#2*11##", "*8*9#6#2*12##",
        "*8*1#15#2*11##", "*8*2#15#2*11##", "*8*3#15#2*411##", "*8*1#15#2#11*12##",
        "*8*1#1#4#21*11##", "*8*9#1#4*20##", "*8*1#5#4#20*11##", "*8*2#1#4*20##", "*8*3#1#4*411##",
        "*8*1#6#2*11##", "*8*1#6#4#125*11##", "*8*1#6#2#125*11", "*8*1#6#2#125*11##x", "*8*1#6#2#12a*11##",
        "*8*1#6#2#*11##", "*8*1#6#2#125*##", "*8*1#6##125*11##", "*8*19*20##", "*#8**35*5*0*0##", "", NULL,
    };

    reset();
    for (int index = 0; frames[index] != NULL; index++) {
        bus(frames[index], index);
        gui(frames[index], index);
    }
    c300x_intercom_frame(&intercom, NULL, 0, OWN, 0);
    state(1, 100);
    state(2, 200);
    state(6, 300);
    state(0, 400);
    state(3, 500);
    state(10, 600);
    assert(event_count == 0 && intercom.phase == C300X_INTERCOM_NONE);
    assert(c300x_intercom_timeout_ms(&intercom, 1000) == -1);
    assert(c300x_intercom_start_frame("*8*1#6#2#125*11##") && c300x_intercom_start_frame("*8*1#14#2#21*4##"));
    assert(!c300x_intercom_start_frame("*8*1#15#2*11##") && !c300x_intercom_start_frame("*8*3#6#2*411##")
           && !c300x_intercom_start_frame(NULL));
}

/* On the aswm channel only the display's own start counts. */
static void gui_channel(void)
{
    reset();
    /* bt_vct's frames come there too: an incoming call is read from OPEN. */
    gui("*8*1#6#2#125*11##", 0);
    gui("*8*1#6#2#125*4##", 10);
    gui("*8*1#6#2#11*11##", 20);
    gui("*8*1#6#4#11*12##", 30);
    assert(event_count == 0);
    bus("*8*1#6#2#125*11##", 100);
    assert(event_count == 1);
    gui("*8*9#6#2*12##", 200);
    gui("*8*2#6#2*11##", 300);
    gui("*8*3#6#2*411##", 400);
    assert(event_count == 1 && intercom.phase == C300X_INTERCOM_RINGING);
    bus("*8*3#6#2*411##", 500);
    /* The own where not known: no frame starts an outgoing call. */
    c300x_intercom_frame(&intercom, "*8*1#6#2#11*12##", 1, "", 600);
    c300x_intercom_frame(&intercom, "*8*1#6#2#11*12##", 1, NULL, 600);
    assert(event_count == 2);
}

/* An unrelated OPEN frame changes neither the published call nor its deadline. */
static void unrelated(const char *text, const char *own)
{
    int before = event_count, timeout = c300x_intercom_timeout_ms(&intercom, 500);
    char old[320], current[320];
    assert(c300x_intercom_json(&intercom, 500, old, sizeof(old)));
    c300x_intercom_frame(&intercom, text, 0, own, 500);
    assert(c300x_intercom_json(&intercom, 500, current, sizeof(current)));
    if (event_count != before || strcmp(old, current) || c300x_intercom_timeout_ms(&intercom, 500) != timeout) {
        fprintf(stderr, "%s changed %s to %s\n", text, old, current);
        assert(0);
    }
}

static void directed_answer(void)
{
    reset();
    gui("*8*1#6#2#11*18##", 0);
    unrelated("*8*2#6#2*19##", OWN);
    unrelated("*8*2#6#2*18#2##", OWN);
    unrelated("*8*2#7#2*18##", OWN);
    unrelated("*8*2#6#4*18##", OWN);
    bus("*8*2#6#2*18##", 600);
    assert(event_count == 2 && intercom.answered && !strcmp(intercom.peer, "18"));

    reset();
    bus("*8*1#6#2#125*11##", 0);
    bus("*8*9#6#2*18##", 100);
    unrelated("*8*2#6#2*18##", OWN); /* The caller did not answer this station. */
    unrelated("*8*2#14#2*11##", OWN);
    unrelated("*8*2#6#2*11##", NULL);
    bus("*8*2#6#2*11##", 600);
    assert(event_count == 3 && intercom.answered && !strcmp(intercom.peer, "18"));
}

static void addressed_end(void)
{
    reset();
    gui("*8*1#6#2#11*18##", 0);
    unrelated("*8*3#6#2*418##", OWN);
    unrelated("*8*3#6#2*11##", OWN);
    unrelated("*8*3#6#2*411#2##", OWN);
    unrelated("*8*3#14#2*411##", OWN);
    unrelated("*8*3#6#4*411##", OWN);
    unrelated("*8*3#6#2*411##", "");
    bus("*8*3#6#2*411##", 600);
    assert(event_count == 2 && intercom.phase == C300X_INTERCOM_ENDED && !intercom.answered);
}

static void external_follow(void)
{
    reset();
    gui("*8*1#7#2#11*18#2##", 0);
    unrelated("*8*2#6#2*19##", OWN);
    unrelated("*8*2#7#2*18##", OWN);
    unrelated("*8*2#6#2*18#3##", OWN);
    unrelated("*8*3#6#2*418##", OWN);
    bus("*8*2#7#2*18#2##", 600);
    unrelated("*8*3#6#2*411##", OWN); /* The apartment interface already took it. */
    bus("*8*3#7#2*411##", 700);
    assert(event_count == 3 && intercom.phase == C300X_INTERCOM_ENDED && !intercom.requested_kind);

    reset();
    bus("*8*1#7#2#125*11##", 0);
    unrelated("*8*2#6#2*11##", OWN); /* This station did not place the call. */
    unrelated("*8*3#6#2*411##", OWN);
    bus("*8*2#7#2*11##", 600);
    assert(intercom.answered && !intercom.requested_kind);
}

static void collective_answer(void)
{
    const char *starts[] = {"*8*1#6#2#11*4##", "*8*1#14#2#11*4##"};
    for (int i = 0; i < 2; i++) {
        reset();
        gui(starts[i], 0);
        unrelated(i ? "*8*2#6#2*18##" : "*8*2#14#2*18##", OWN);
        unrelated(i ? "*8*2#14#2*4##" : "*8*2#6#2*4##", OWN);
        unrelated(i ? "*8*2#14#2*20##" : "*8*2#6#2*20##", OWN);
        bus(i ? "*8*2#14#2*18##" : "*8*2#6#2*18##", 600);
        assert(event_count == 2 && intercom.answered && !strcmp(intercom.peer, "18"));
        unrelated(i ? "*8*2#14#2*19##" : "*8*2#6#2*19##", OWN);
        bus(i ? "*8*3#14#2*411##" : "*8*3#6#2*411##", 700);
        assert(event_count == 3 && intercom.phase == C300X_INTERCOM_ENDED);
    }
}

/* A station at address 25: its own where is 125, the placeholder bt_vct
 * puts in front of an incoming internal, external and general call. Its call
 * state tells its own calls (5) from incoming ones (1, 2). */
#define PLACEHOLDER_OWN "125"
static void bus_at_25(const char *frame, long long now) { c300x_intercom_frame(&intercom, frame, 0, PLACEHOLDER_OWN, now); }
static void gui_at_25(const char *frame, long long now) { c300x_intercom_frame(&intercom, frame, 1, PLACEHOLDER_OWN, now); }

static void no_incoming(const char *frame, const char *own)
{
    reset();
    c300x_intercom_frame(&intercom, frame, 0, own, 100);
    state(1, 200);
    state(2, 300);
    bus("*8*9#6#2*18##", 400);
    assert(event_count == 0 && intercom.phase == C300X_INTERCOM_NONE);
}

static void foreign_open_target(void)
{
    no_incoming("*8*1#6#2#125*12##", OWN);
    no_incoming("*8*1#7#2#125*11#2##", OWN);
    no_incoming("*8*1#14#2#21*40##", OWN);
}

static void wrong_open_placeholder(void)
{
    no_incoming("*8*1#6#2#12*11##", OWN);
    no_incoming("*8*1#7#2#21*11##", OWN);
    no_incoming("*8*1#14#2#125*4##", OWN);
    no_incoming("*8*1#6#2#21*4##", OWN);
}

static void external_is_not_collective(void)
{
    no_incoming("*8*1#7#2#125*4##", OWN);
}

static void own_where_unavailable(void)
{
    no_incoming("*8*1#6#2#125*11##", NULL);
    no_incoming("*8*1#7#2#125*12##", "");
    c300x_intercom_frame(&intercom, "*8*1#6#2#125*4##", 0, NULL, 500);
    assert(event_count == 1 && !intercom.outgoing && !strcmp(intercom.kind, "general"));
    reset();
    c300x_intercom_frame(&intercom, "*8*1#14#2#21*4##", 0, "", 100);
    assert(event_count == 1 && !intercom.outgoing && !strcmp(intercom.kind, "pager"));
}

static void foreign_unicast_at_25(void)
{
    for (int code = 1; code <= 2; code++) {
        no_incoming("*8*1#6#2#125*12##", PLACEHOLDER_OWN);
        reset();
        state(code, 1);
        bus_at_25("*8*1#7#2#125*12##", 2);
        assert(event_count == 0);
        /* A previous OPEN to everyone must not license a different held ASWM frame. */
        reset();
        bus_at_25("*8*1#6#2#125*4##", 1);
        gui_at_25("*8*1#6#2#125*12##", 2);
        state(code, 3);
        assert(event_count == 0);
    }
    reset();
    bus_at_25("*8*1#7#2#125*12##", 5);
    state(5, 6);
    assert(event_count == 1 && intercom.outgoing && !strcmp(intercom.peer, "12"));
    reset();
    bus_at_25("*8*1#6#2#125*125##", 8);
    assert(event_count == 1 && !intercom.outgoing);
}

static void own_where_is_placeholder(void)
{
    /* The station at 13 calls every unit; this station answers. */
    reset();
    bus_at_25("*8*1#6#2#125*4##", 0);
    assert(event_count == 0);
    state(1, 50);
    expect(1, "{\"phase\":\"ringing\",\"direction\":\"incoming\",\"kind\":\"general\",\"requested_kind\":null,\"peer\":null,\"call_seq\":1,\"answered\":false,\"update\":false}");
    bus_at_25("*8*9#6#2*13##", 400);
    expect(2, "{\"phase\":\"ringing\",\"direction\":\"incoming\",\"kind\":\"general\",\"requested_kind\":null,\"peer\":\"13\",\"call_seq\":1,\"answered\":false,\"update\":true}");
    state(6, 5000);
    expect(3, "{\"phase\":\"answered\",\"direction\":\"incoming\",\"kind\":\"general\",\"requested_kind\":null,\"peer\":\"13\",\"call_seq\":1,\"answered\":true,\"update\":false}");
    bus_at_25("*8*2#6#2*125##", 5010);
    assert(event_count == 3);
    state(0, 9000);
    expect(4, "{\"phase\":\"ended\",\"direction\":\"incoming\",\"kind\":\"general\",\"requested_kind\":null,\"peer\":\"13\",\"call_seq\":1,\"answered\":true,\"update\":false,"
              "\"reason\":\"station_idle\"}");

    /* Its own general call: the display's frame waits for state 5. */
    gui_at_25("*8*1#6#2#125*4##", 20000);
    assert(event_count == 4);
    state(5, 20300);
    expect(5, "{\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":\"general\",\"requested_kind\":null,\"peer\":null,\"call_seq\":2,\"answered\":false,\"update\":false}");
    state(0, 50000);
    /* Its own call to the unit at 12: frame first, or state first. */
    gui_at_25("*8*1#6#2#125*12##", 60000);
    state(5, 60200);
    expect(7, "{\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"12\",\"call_seq\":3,\"answered\":false,\"update\":false}");
    state(0, 65000);
    state(5, 70000);
    gui_at_25("*8*1#6#2#125*12##", 70100);
    expect(10, "{\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"12\",\"call_seq\":4,\"answered\":false,\"update\":true}");
    state(0, 75000);
    assert(event_count == 11);

    /* An incoming call's frame on aswm, its ringing state, then its frame on OPEN. */
    gui_at_25("*8*1#6#2#125*4##", 80000);
    state(1, 80050);
    assert(event_count == 11);
    bus_at_25("*8*1#6#2#125*4##", 80060);
    expect(12, "{\"phase\":\"ringing\",\"direction\":\"incoming\",\"kind\":\"general\",\"requested_kind\":null,\"peer\":null,\"call_seq\":5,\"answered\":false,\"update\":false}");
    state(0, 90000);
    assert(event_count == 13);
    /* A held frame the call state does not follow in time names no call. */
    gui_at_25("*8*1#6#2#125*12##", 100000);
    state(5, 100000 + C300X_INTERCOM_HOLD_MS + 1);
    expect(14, "{\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":null,\"requested_kind\":null,\"peer\":null,\"call_seq\":6,\"answered\":false,\"update\":false}");
}

static void held_open_age_at_25(void)
{
    const char *general = "*8*1#6#2#125*4##";
    for (int code = 1; code <= 2; code++) {
        reset();
        bus_at_25(general, 100);
        gui_at_25(general, 4500);
        state(code, 5101);
        assert(event_count == 0);
        reset();
        bus_at_25(general, 100);
        gui_at_25(general, 4500);
        state(code, 5100);
        assert(event_count == 1 && !intercom.outgoing);
    }
    reset();
    bus_at_25(general, 100);
    gui_at_25(general, 4500);
    state(5, 5101);
    assert(event_count == 1 && intercom.outgoing && !strcmp(intercom.kind, "general"));
}

/* Two stations at where 11 (both ring for the door) call each other with
 * *8*1#6#2#11*11##: the frame names no direction. Recorded 2026-12-06 on the
 * calling station: the start on aswm only, then state 5; the other station
 * answers (its where is the own one), then the caller hangs up. */
static void expect_end_frame(void)
{
    char frame[32];

    assert(!strcmp(c300x_intercom_end_frame(&intercom, OWN, frame, sizeof(frame)), "internal"));
    assert(!strcmp(frame, "*8*3#6#2*411##"));
}

static void same_address_caller_answered(void)
{
    reset();
    gui("*8*80#6#2*11##", 21690);
    gui("*8*1#6#2#11*11##", 23340);
    gui("*8*1#6#2#11*11##", 23340);
    assert(event_count == 0);
    state(5, 23580);
    expect(1, "{\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"11\",\"call_seq\":1,\"answered\":false,\"update\":false}");
    expect_end_frame();
    gui("*8*2#6#2*11##", 29570);
    state(6, 29800);
    gui("*8*2#6#2*11##", 29800);
    assert(event_count == 1);
    bus("*8*2#6#2*11##", 29820);
    expect(2, "{\"phase\":\"answered\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"11\",\"call_seq\":1,\"answered\":true,\"update\":false}");
    expect_end_frame();
    gui("*8*84*11##", 32990);
    gui("*8*85*11##", 33350);
    gui("*8*3#6#2*411##", 33850);
    gui("*8*3#6#2*411##", 33850);
    bus("*8*3#6#2*411##", 33860);
    expect(3, "{\"phase\":\"ended\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"11\",\"call_seq\":1,\"answered\":true,\"update\":false,"
              "\"reason\":\"end_frame\"}");
    state(0, 33990);
    gui("*8*3#6#2*411##", 34010);
    bus("*8*3#6#2*411##", 34020);
    assert(event_count == 3);

    /* The call state before the display's frame: the frame names the call. */
    state(5, 50000);
    gui("*8*1#6#2#11*11##", 50030);
    expect(5, "{\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"11\",\"call_seq\":2,\"answered\":false,\"update\":true}");
}

/* The second recorded call: the caller hangs up before an answer (5, 6, end, 0). */
static void same_address_caller_unanswered(void)
{
    reset();
    gui("*8*80#6#2*11##", 39800);
    gui("*8*1#6#2#11*11##", 40930);
    gui("*8*1#6#2#11*11##", 40940);
    state(5, 41210);
    expect(1, "{\"phase\":\"ringing\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"11\",\"call_seq\":1,\"answered\":false,\"update\":false}");
    gui("*8*84*11##", 45350);
    gui("*8*85*11##", 45620);
    state(6, 45630);
    assert(event_count == 1 && intercom.phase == C300X_INTERCOM_RINGING);
    gui("*8*3#6#2*411##", 46040);
    gui("*8*3#6#2*411##", 46040);
    bus("*8*3#6#2*411##", 46050);
    expect(2, "{\"phase\":\"ended\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"11\",\"call_seq\":1,\"answered\":false,\"update\":false,"
              "\"reason\":\"end_frame\"}");
    state(0, 46170);
    gui("*8*3#6#2*411##", 46190);
    bus("*8*3#6#2*411##", 46200);
    assert(event_count == 2);

    /* Without an end frame the idle state ends it. */
    gui("*8*1#6#2#11*11##", 60000);
    state(5, 60200);
    state(6, 64000);
    state(0, 64500);
    expect(4, "{\"phase\":\"ended\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"11\",\"call_seq\":2,\"answered\":false,\"update\":false,"
              "\"reason\":\"station_idle\"}");
}

/* The same two calls on the called station: the start on aswm, state 1, the
 * start on OPEN, the caller in *8*9, answered here (state 6) and ended by the
 * caller; then the unanswered one. */
static void same_address_callee(void)
{
    reset();
    gui("*8*1#6#2#11*11##", 23910);
    state(1, 23910);
    gui("*8*1#6#2#11*11##", 23970);
    assert(event_count == 0);
    bus("*8*1#6#2#11*11##", 23980);
    expect(1, "{\"phase\":\"ringing\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":null,\"call_seq\":1,\"answered\":false,\"update\":false}");
    expect_end_frame();
    gui("*8*9#6#2*11##", 25770);
    state(2, 25780);
    bus("*8*9#6#2*11##", 25800);
    expect(2, "{\"phase\":\"ringing\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"11\",\"call_seq\":1,\"answered\":false,\"update\":true}");
    state(4, 27060);
    gui("*8*84*11##", 29190);
    gui("*8*85*11##", 29560);
    gui("*8*2#6#2*11##", 29570);
    gui("*8*100#6#2*11##", 29660);
    state(6, 29870);
    expect(3, "{\"phase\":\"answered\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"11\",\"call_seq\":1,\"answered\":true,\"update\":false}");
    bus("*8*2#6#2*11##", 29900);
    bus("*8*100#6#2*11##", 29930);
    assert(event_count == 3);
    expect_end_frame();
    gui("*8*3#6#2*411##", 33950);
    state(0, 34120);
    expect(4, "{\"phase\":\"ended\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"11\",\"call_seq\":1,\"answered\":true,\"update\":false,"
              "\"reason\":\"station_idle\"}");
    bus("*8*3#6#2*411##", 34150);
    assert(event_count == 4);

    gui("*8*1#6#2#11*11##", 41530);
    state(1, 41530);
    gui("*8*1#6#2#11*11##", 41550);
    bus("*8*1#6#2#11*11##", 41560);
    expect(5, "{\"phase\":\"ringing\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":null,\"call_seq\":2,\"answered\":false,\"update\":false}");
    gui("*8*9#6#2*11##", 43430);
    state(2, 43440);
    bus("*8*9#6#2*11##", 43470);
    state(4, 44600);
    gui("*8*3#6#2*411##", 46150);
    state(0, 46180);
    bus("*8*3#6#2*411##", 46180);
    assert(event_count == 7);
    expect(6, "{\"phase\":\"ringing\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"11\",\"call_seq\":2,\"answered\":false,\"update\":true}");
    expect(7, "{\"phase\":\"ended\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"11\",\"call_seq\":2,\"answered\":false,\"update\":false,"
              "\"reason\":\"station_idle\"}");

    /* The OPEN start before the call state: a call to this station. */
    reset();
    bus("*8*1#6#2#11*11##", 100);
    expect(1, "{\"phase\":\"ringing\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":null,\"call_seq\":1,\"answered\":false,\"update\":false}");
    state(1, 150);
    assert(event_count == 1);
    /* The aswm start alone, without state 5, names no call. */
    reset();
    gui("*8*1#6#2#11*11##", 100);
    state(1, 150);
    state(2, 200);
    state(0, 300);
    assert(event_count == 0 && intercom.phase == C300X_INTERCOM_NONE);
}

/* A lost end frame and a lost idle state do not leave the call open. */
static void timeout_and_json(void)
{
    char json[256];

    reset();
    assert(c300x_intercom_json(&intercom, 0, json, sizeof(json)) && strcmp(json, "null") == 0);
    bus("*8*1#6#2#125*11##", 1000);
    assert(c300x_intercom_timeout_ms(&intercom, 1000) == C300X_INTERCOM_RINGING_TIMEOUT_MS);
    bus("*8*9#6#2*12##", 2000);
    c300x_intercom_tick(&intercom, 2000 + C300X_INTERCOM_RINGING_TIMEOUT_MS - 1);
    assert(event_count == 2);
    assert(c300x_intercom_json(&intercom, 3000, json, sizeof(json)));
    assert(strcmp(json, "{\"phase\":\"ringing\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"12\","
                        "\"call_seq\":1,\"intercom_call_id\":\"1234abcd-1\",\"answered\":false,\"reason\":null,\"age_ms\":2000}") == 0);
    c300x_intercom_tick(&intercom, 2000 + C300X_INTERCOM_RINGING_TIMEOUT_MS);
    expect(3, "{\"phase\":\"ended\",\"direction\":\"incoming\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"12\",\"call_seq\":1,\"answered\":false,\"update\":false,"
              "\"reason\":\"timeout\"}");
    assert(c300x_intercom_timeout_ms(&intercom, 200000) == -1);
    assert(c300x_intercom_json(&intercom, 200000, json, sizeof(json)));
    assert(strstr(json, "\"phase\":\"ended\"") && strstr(json, "\"reason\":\"timeout\",\"age_ms\":199000}"));
    assert(!c300x_intercom_json(&intercom, 200000, json, 40));

    gui("*8*1#6#2#11*12##", 300000);
    state(5, 300010);
    bus("*8*2#6#2*12##", 301000);
    assert(c300x_intercom_timeout_ms(&intercom, 301000) == C300X_INTERCOM_ANSWERED_TIMEOUT_MS);
    c300x_intercom_tick(&intercom, 301000 + C300X_INTERCOM_ANSWERED_TIMEOUT_MS);
    expect(6, "{\"phase\":\"ended\",\"direction\":\"outgoing\",\"kind\":\"internal\",\"requested_kind\":null,\"peer\":\"12\",\"call_seq\":2,\"answered\":true,\"update\":false,"
              "\"reason\":\"timeout\"}");
}

int main(int argc, char **argv)
{
    static const struct {
        const char *name;
        void (*run)(void);
    } cases[] = {
        {"incoming_internal_caller_late", incoming_internal_caller_late},
        {"incoming_general", incoming_general},
        {"answered_elsewhere", answered_elsewhere},
        {"outgoing_with_gui_frame", outgoing_with_gui_frame},
        {"outgoing_without_gui_frame", outgoing_without_gui_frame},
        {"outgoing_recorded", outgoing_recorded},
        {"no_intercom_call", no_intercom_call},
        {"gui_channel", gui_channel},
        {"directed_answer", directed_answer},
        {"addressed_end", addressed_end},
        {"external_follow", external_follow},
        {"collective_answer", collective_answer},
        {"timeout_and_json", timeout_and_json},
        {"outgoing_external", outgoing_external},
        {"own_where_is_placeholder", own_where_is_placeholder},
        {"foreign_open_target", foreign_open_target},
        {"wrong_open_placeholder", wrong_open_placeholder},
        {"external_is_not_collective", external_is_not_collective},
        {"own_where_unavailable", own_where_unavailable},
        {"foreign_unicast_at_25", foreign_unicast_at_25},
        {"held_open_age_at_25", held_open_age_at_25},
        {"same_address_caller_answered", same_address_caller_answered},
        {"same_address_caller_unanswered", same_address_caller_unanswered},
        {"same_address_callee", same_address_callee},
    };

    for (size_t index = 0; argc == 2 && index < sizeof(cases) / sizeof(cases[0]); index++) {
        if (strcmp(argv[1], cases[index].name) == 0) {
            cases[index].run();
            printf("ok %s\n", argv[1]);
            return 0;
        }
    }
    return 2;
}
