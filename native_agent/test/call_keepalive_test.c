/* The keep-alive of a conversation the agent holds, on the call table with
 * the frames and times of c300x-ha-device-20260615-233423 (1.7.19, one
 * unit at 20: ring 36.37 s, Home Assistant answers at 51.58 s, the station
 * ends the call at 111.70 s) and of a three-unit installation (20#2, 21,
 * 22). Every time is given to the table: no clock runs. */
#include <assert.h>
#include <stdio.h>
#include <string.h>

#include "../src/call_keepalive.h"
#include "../src/outdoor_units.h"
#include "../src/station_archive.h"

static struct c300x_outdoor_units units;
static struct c300x_calls calls;
static void ignore(void *context, const char *type, const char *data) { (void)context; (void)type; (void)data; }
static struct c300x_call_sink sink = {ignore, NULL, &units, NULL};
static struct c300x_call_media media;
static char sent[C300X_CALL_KEEP_FRAME_LEN];

static const char *CONF =
    "<setup><vdes><communication><vde_enabled>1</vde_enabled><dev>1</dev><address>0</address>"
    "<p_default>\n<dev>2</dev>\n<address>0</address>\n</p_default></communication></vdes></setup>";
static const char *ARCHIVE_THREE =
    "<?xml version=\"1.0\"?><archive>"
    "<obj where=\"0\" cid=\"10050\" dev=\"2\" lock=\"0\" staircase=\"0\">"
    "<ist uii=\"114\" where=\"0#2\" descr=\"Gate\"/><ist uii=\"115\" where=\"1\" descr=\"A\"/>"
    "<ist uii=\"116\" where=\"2\" descr=\"B\"/></obj></archive>";

#define RING 36370
#define ANSWER 51580

static void reset(const char *archive)
{
    struct c300x_station_archive station;
    memset(&units, 0, sizeof(units));
    c300x_station_archive_parse(&station, archive, CONF);
    c300x_outdoor_units_build(&units, &station, archive ? "ok" : "missing", "20");
    c300x_calls_init(&calls, "8f3a1c2e");
    memset(&media, 0, sizeof(media));
}

static void frame(const char *text, long long now) { c300x_calls_frame(&calls, &sink, text, "11", now); }
static void station(int code, long long now) { c300x_calls_station(&calls, &sink, &media, code, now); }

/* The ring of the capture up to the ringtone's end; caller NULL: no caller frame came. */
static void rings(const char *caller)
{
    c300x_calls_ring(&calls, &sink, RING);
    station(1, RING + 10);
    if (caller != NULL) frame(caller, RING + 350);
    station(2, RING + 470);
    station(4, RING + 2900);
    media.ring_leg = 1;
}

/* Home Assistant answers the agent's ring leg; the station reports the conversation. */
static void ha_answers(void)
{
    media.ha_answered = 1;
    c300x_calls_answer_seen(&calls, &sink, &media, ANSWER);
    station(6, ANSWER + 40);
    frame("*8*100#1#4*20##", ANSWER + 100);
}

/* The frame taken at this time after the answer, "" when none was due or allowed. */
static const char *at(long long after)
{
    sent[0] = '\0';
    struct c300x_call *call = c300x_call_keepalive_take(&calls, &media, ANSWER + after, sent, sizeof(sent));
    assert((call != NULL) == (sent[0] != '\0'));
    assert(call == NULL || call == &calls.items[0]);
    /* One frame per due time. */
    char again[C300X_CALL_KEEP_FRAME_LEN];
    assert(c300x_call_keepalive_take(&calls, &media, ANSWER + after, again, sizeof(again)) == NULL);
    return sent;
}

static int wait_at(long long after) { return c300x_call_keepalive_timeout_ms(&calls, ANSWER + after); }

/* A frame every 51 s, the last one a station timer before the limit: 51 s,
 * 102 s, 120 s, so the station's own 60 s end the call at 180 s. */
static void ha_call_kept(void)
{
    reset(NULL);
    rings("*8*9#1#4*20##");
    ha_answers();
    assert(wait_at(100) == C300X_CALL_KEEP_CALL_MS - 100);
    assert(!strcmp(at(50999), "") && wait_at(50999) == 1);
    assert(wait_at(51000) == 0 && !strcmp(at(51000), "*8*67*20##"));
    assert(wait_at(51000) == 51000);
    assert(!strcmp(at(101999), ""));
    assert(!strcmp(at(102000), "*8*67*20##"));
    assert(wait_at(102000) == 18000);
    assert(!strcmp(at(119999), ""));
    assert(!strcmp(at(120000), "*8*67*20##"));
    assert(C300X_CALL_KEEP_MAX_MS - C300X_CALL_KEEP_STATION_MS == 120000);
    for (long long after = 120001; after < 400000; after += 997) {
        assert(wait_at(after) == -1 && !strcmp(at(after), ""));
    }
    /* A loop that comes late sends once and stays within the limit. */
    reset(NULL);
    rings("*8*9#1#4*20##");
    ha_answers();
    assert(!strcmp(at(58000), "*8*67*20##") && wait_at(58000) == 51000);
    assert(!strcmp(at(131000), "*8*67*20##") && wait_at(131000) == -1);
    assert(!strcmp(at(182000), ""));
}

/* The frame takes the answering machine's path while a ring is not
 * answered: none before the answer, however long it rings. */
static void none_while_ringing(void)
{
    reset(NULL);
    rings("*8*9#1#4*20##");
    for (long long after = -15000; after < 80000; after += 250) {
        assert(wait_at(after) == -1 && !strcmp(at(after), ""));
    }
    /* The state decides, whatever else the call carries. */
    media.ha_answered = 1;
    calls.station_state = 6;
    calls.items[0].answered_by = "ha";
    calls.items[0].answered_ms = ANSWER;
    assert(calls.items[0].state == C300X_CALL_RINGING);
    assert(wait_at(51000) == -1 && !strcmp(at(51000), ""));
}

/* The display, the app and the answering machine run the station's own
 * machinery: their calls get no frame. */
static void none_for_station_answers(void)
{
    reset(NULL);
    rings("*8*9#1#4*20##");
    frame("*8*2#1#4*11##", ANSWER);
    c300x_calls_answer_seen(&calls, &sink, &media, ANSWER);
    station(6, ANSWER + 40);
    assert(!strcmp(calls.items[0].answered_by, "station"));
    for (long long after = 0; after < 200000; after += 500) assert(wait_at(after) == -1 && !strcmp(at(after), ""));

    reset(NULL);
    rings("*8*9#1#4*20##");
    station(7, ANSWER);
    assert(!strcmp(calls.items[0].answered_by, "answering_machine"));
    for (long long after = 0; after < 200000; after += 500) assert(wait_at(after) == -1 && !strcmp(at(after), ""));
}

/* A hang-up that runs, a ring leg that is gone and an ended call get none. */
static void none_after_hangup(void)
{
    reset(NULL);
    rings("*8*9#1#4*20##");
    ha_answers();
    media.ha_hangup = 1;
    assert(!strcmp(at(51000), ""));
    c300x_calls_end(&calls, &sink, calls.items[0].id, "hangup", ANSWER + 51100);
    media.ha_hangup = 0;
    for (long long after = 51100; after < 200000; after += 500) assert(wait_at(after) == -1 && !strcmp(at(after), ""));

    reset(NULL);
    rings("*8*9#1#4*20##");
    ha_answers();
    assert(!strcmp(at(51000), "*8*67*20##"));
    media.ring_leg = 0;
    assert(!strcmp(at(102000), "") && !strcmp(at(120000), ""));

    /* The station no longer reports a conversation. */
    reset(NULL);
    rings("*8*9#1#4*20##");
    ha_answers();
    station(0, ANSWER + 50000);
    assert(!strcmp(at(51000), ""));
    reset(NULL);
    rings("*8*9#1#4*20##");
    media.ha_answered = 1;
    c300x_calls_answer_seen(&calls, &sink, &media, ANSWER);
    assert(calls.station_state == 4 && !strcmp(at(51000), ""));
}

/* Only a caller frame proves the unit: a call the default unit stands in
 * for, and one that names none, get no frame. */
static void none_without_caller_frame(void)
{
    reset(NULL);
    rings(NULL);
    c300x_calls_tick(&calls, &sink, &media, RING + 1000);
    assert(!strcmp(calls.items[0].attribution, "default_fallback") && !strcmp(calls.items[0].unit, "20"));
    ha_answers();
    assert(!strcmp(at(51000), "") && !strcmp(at(102000), "") && !strcmp(at(120000), ""));

    reset(NULL);
    rings(NULL);
    ha_answers();
    assert(!strcmp(calls.items[0].attribution, "pending"));
    assert(!strcmp(at(51000), ""));
    /* c300x-ring-answer-20260703-185353: the caller frame came after the answer. */
    reset(NULL);
    rings(NULL);
    ha_answers();
    frame("*8*9#1#4*20##", ANSWER + 25);
    assert(!strcmp(at(51000), "*8*67*20##"));
    /* Only an address goes into the frame. */
    static const char *const none[] = {"", "#2", "2x", "20*1"};
    for (size_t index = 0; index < sizeof(none) / sizeof(none[0]); index++) {
        reset(NULL);
        rings("*8*9#1#4*20##");
        ha_answers();
        snprintf(calls.items[0].caller_where, sizeof(calls.items[0].caller_where), "%s", none[index]);
        assert(!strcmp(at(51000), ""));
    }
    /* A caller frame the agent could not take does not prove the unit. */
    reset(NULL);
    rings("*8*9#1#4*20##");
    ha_answers();
    calls.items[0].latest_press_identified = 0;
    assert(!strcmp(at(51000), ""));
    /* Nor does an address the call still carries while the default names its unit. */
    reset(NULL);
    rings("*8*9#1#4*20##");
    ha_answers();
    calls.items[0].attribution = "default_fallback";
    assert(!strcmp(at(51000), ""));
}

/* The frame goes to the address the caller frame named, as it named it. */
static void address_of_the_caller_frame(void)
{
    reset(ARCHIVE_THREE);
    rings("*8*9#1#4*20#2##");
    ha_answers();
    assert(!strcmp(calls.items[0].unit, "20"));
    assert(!strcmp(at(51000), "*8*67*20#2##"));

    reset(ARCHIVE_THREE);
    rings("*8*9#1#4*22##");
    ha_answers();
    assert(!strcmp(at(51000), "*8*67*22##"));
    /* Another entrance pressed during the conversation: the frames went to
     * 22, and no frame follows the call to another address. */
    c300x_calls_ring(&calls, &sink, ANSWER + 60000);
    assert(!strcmp(at(102000), ""));
    frame("*8*9#1#4*21##", ANSWER + 60350);
    assert(!strcmp(calls.items[0].unit, "21"));
    assert(!strcmp(at(120000), ""));
}

/* Without the station nothing is sent; the calls list counts it. */
static void counted(void)
{
    char json[4096];
    reset(NULL);
    rings("*8*9#1#4*20##");
    ha_answers();
    c300x_call_keepalive_run(&calls, &media, NULL, ANSWER + 50000);
    assert(calls.items[0].keepalives == 0 && calls.items[0].keepalive_errors == 0);
    c300x_call_keepalive_run(&calls, &media, NULL, ANSWER + 51000);
    assert(calls.items[0].keepalives == 0 && calls.items[0].keepalive_errors == 1);
    assert(c300x_calls_json(&calls, &media, ANSWER + 51000, json, sizeof(json)));
    assert(strstr(json, "\"keepalives\":0,\"keepalive_errors\":1}") != NULL);
}

int main(int argc, char **argv)
{
    static const struct { const char *name; void (*run)(void); } cases[] = {
        {"ha_call_kept", ha_call_kept},
        {"none_while_ringing", none_while_ringing},
        {"none_for_station_answers", none_for_station_answers},
        {"none_after_hangup", none_after_hangup},
        {"none_without_caller_frame", none_without_caller_frame},
        {"address_of_the_caller_frame", address_of_the_caller_frame},
        {"counted", counted},
    };
    for (size_t index = 0; argc == 2 && index < sizeof(cases) / sizeof(cases[0]); index++) {
        if (strcmp(argv[1], cases[index].name) == 0) {
            cases[index].run();
            printf("ok %s\n", argv[1]);
            return 0;
        }
    }
    fprintf(stderr, "unknown case\n");
    return 2;
}
