/* An outdoor unit without a camera: what the agent learns of it, and a
 * fixed view of it that goes on with audio only. The layout
 * is a tester's C300X 1.7.x: units at 20, 21 and 23, where 23 ("Scala A")
 * has no camera. */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <unistd.h>

#include "../src/c300x_agent.h"
#include "../src/http_calls.h"
#include "../src/media_scoped.h"
#include "../src/outdoor_units.h"
#include "station_archive_files.h"
#include "../src/unit_media.h"
#include "../src/video_rtsp.h"

static char dir[128], media[300];
static int played;
static unsigned clock_reads;
long long __real_c300x_monotonic_ms(void);
long long __wrap_c300x_monotonic_ms(void)
{
    clock_reads++;
    return __real_c300x_monotonic_ms();
}
static const struct c300x_video *simulated;
static unsigned long sip_session, session_at_end;

void __real_c300x_media_scoped_call_state(bool, const char *, unsigned int, const char *, const char *);
void __wrap_c300x_media_scoped_call_state(bool busy, const char *ring_id, unsigned int press,
                                          const char *preview_id, const char *unit)
{
    /* The receiver accepts A's SIP leg immediately before A's end is published. */
    if (!ring_id && session_at_end) {
        sip_session = session_at_end;
        session_at_end = 0;
    }
    __real_c300x_media_scoped_call_state(busy, ring_id, press, preview_id, unit);
}

void __real_c300x_media_bridge_status(const struct c300x_video *, struct c300x_video_status *);
void __wrap_c300x_media_bridge_status(const struct c300x_video *video, struct c300x_video_status *status)
{
    assert(video != NULL);
    if (video != simulated) {
        __real_c300x_media_bridge_status(video, status);
        return;
    }
    if (session_at_end) return;
    status->bridge_running = status->ring_call_active = status->ring_media_active = status->ring_audio_only = 1;
    status->picture_session = sip_session;
}

static void frames(void)
{
    char where[C300X_UNIT_WHERE_LEN];
    int video = -1;

    assert(c300x_unit_media_frame("*8*9#1#2*23##", NULL, &video, where, sizeof(where)) && video == 0
           && !strcmp(where, "23"));
    assert(c300x_unit_media_frame("*8*9#1#4*20#2##", "112", &video, where, sizeof(where)) && video == 1
           && !strcmp(where, "20#2"));
    /* The tester's view of 23 from the station at 112: *8*1#5#2#23*112## and *8*9#5#2*23##. */
    assert(c300x_unit_media_frame("*8*1#5#2#23*112##", "112", &video, where, sizeof(where)) && video == 0
           && !strcmp(where, "23"));
    /* Another indoor unit's audio view, of a unit that may have a camera, and
     * a view's caller frame, which names no indoor unit, tell nothing. */
    assert(!c300x_unit_media_frame("*8*1#5#2#20*113##", "112", &video, where, sizeof(where)));
    assert(!c300x_unit_media_frame("*8*1#5#2#20*1121##", "112", &video, where, sizeof(where)));
    assert(!c300x_unit_media_frame("*8*1#5#2#20*11##", "112", &video, where, sizeof(where)));
    assert(!c300x_unit_media_frame("*8*1#5#2#23*112##", "", &video, where, sizeof(where)));
    assert(!c300x_unit_media_frame("*8*1#5#2#23*112##", NULL, &video, where, sizeof(where)));
    assert(!c300x_unit_media_frame("*8*9#5#2*23##", "112", &video, where, sizeof(where)));
    /* A view's mode 4 is the station's request; the ring frame's 21 is a literal. */
    assert(!c300x_unit_media_frame("*8*9#5#4*20##", "11", &video, where, sizeof(where)));
    assert(!c300x_unit_media_frame("*8*1#5#4#20*11##", "11", &video, where, sizeof(where)));
    assert(!c300x_unit_media_frame("*8*1#1#4#21*11##", "11", &video, where, sizeof(where)));
    /* The display's channel and the app's call are no unit. */
    assert(!c300x_unit_media_frame("*8*1#15#2*11##", "11", &video, where, sizeof(where)));
    assert(!c300x_unit_media_frame("*8*9#6#2*11##", "11", &video, where, sizeof(where)));
    assert(!c300x_unit_media_frame("*8*9#1#3*21##", "11", &video, where, sizeof(where)));
    assert(!c300x_unit_media_frame("*8*9#1#2*##", "11", &video, where, sizeof(where)));
}

static void store(void)
{
    struct c300x_outdoor_units units = {0};
    static const struct c300x_station_archive nothing;
    char json[C300X_OUTDOOR_UNITS_JSON_SIZE];
    int changed;

    unlink(media);
    assert(c300x_unit_media_get(media, "23") == -1);
    assert(c300x_unit_media_learn(media, "23", 0) == 1);
    assert(c300x_unit_media_learn(media, "23", 0) == 0);
    assert(c300x_unit_media_learn(media, "20", 1) == 1);
    assert(c300x_unit_media_get(media, "23") == 0 && c300x_unit_media_get(media, "20") == 1);
    assert(!c300x_unit_media_learn(media, "23", -1) && !c300x_unit_media_learn("", "23", 1));

    c300x_outdoor_units_build(&units, &nothing, "missing", "20");
    assert(c300x_outdoor_units_note_caller(&units, "23", &changed) == 1 && changed);
    assert(c300x_outdoor_units_note_caller(&units, "21", &changed) == 2 && changed);
    assert(units.items[0].video == -1 && units.items[1].video == -1);
    c300x_unit_media_apply(&units, media);
    assert(units.items[0].video == 1 && units.items[1].video == 0 && units.items[2].video == -1);
    assert(c300x_outdoor_units_json(&units, NULL, 0, 1, 1, json, sizeof(json)));
    assert(strstr(json, "\"id\":\"20\",") && strstr(json, "\"default\":true,\"video\":true,\"door\":null"));
    assert(strstr(json, "\"id\":\"23\",") && strstr(json, "\"default\":false,\"video\":false,\"door\":null"));
    assert(strstr(json, "\"id\":\"21\",") && strstr(json, "\"default\":false,\"video\":null,\"door\":null"));
}

struct sink {
    int changed;
};

static void emit(void *context, const char *type, const char *data)
{
    (void)data;
    if (!strcmp(type, "outdoor_units.changed")) ((struct sink *)context)->changed++;
}

static void hub(const struct c300x_config *config)
{
    static struct c300x_call_hub hub;
    struct sink sink = {0};
    char event[256];

    unlink(media);
    c300x_call_hub_init(&hub, config, emit, &sink);
    assert(!strcmp(hub.media_path, media));
    clock_reads = 0;
    for (int i = 0; i < 100; ++i) c300x_call_hub_tick(&hub);
    if (clock_reads != 100) fprintf(stderr, "idle: %u clock reads\n", clock_reads);
    assert(clock_reads == 100);
    /* The audio unit rings: its caller frame says mode 2. */
    c300x_call_hub_frame(&hub, "*8*1#1#2#23*11##");
    assert(c300x_call_hub_event(&hub, "doorbell.pressed", "{}", event, sizeof(event)) == 2);
    c300x_call_hub_frame(&hub, "*8*9#1#2*23##");
    assert(c300x_unit_media_get(media, "23") == 0 && sink.changed >= 1);
    int before = sink.changed;
    c300x_call_hub_frame(&hub, "*8*9#1#2*23##");
    assert(sink.changed == before);
    /* Learning a media capability must not replace the learned address file. */
    struct stat addresses, current;
    assert(stat(hub.seen_path, &addresses) == 0);
    /* The default unit with a camera. */
    c300x_call_hub_frame(&hub, "*8*9#1#4*20##");
    assert(c300x_unit_media_get(media, "20") == 1);
    assert(stat(hub.seen_path, &current) == 0 && current.st_ino == addresses.st_ino);
    /* Another indoor unit (12) talks to 20 with audio only: 20 keeps its camera.
     * This station's own audio view of a known unit does report its capability. */
    strcpy(hub.own_where, "11");
    before = sink.changed;
    c300x_call_hub_frame(&hub, "*8*1#5#2#20*12##");
    c300x_call_hub_frame(&hub, "*8*9#5#2*20##");
    assert(c300x_unit_media_get(media, "20") == 1 && sink.changed == before);
    c300x_call_hub_frame(&hub, "*8*1#5#2#20*11##");
    assert(c300x_unit_media_get(media, "20") == 0 && sink.changed == before + 1);
    const struct c300x_outdoor_units *units = c300x_call_hub_load_units(&hub);
    int unit = c300x_outdoor_units_find_id(units, "23");
    assert(unit >= 0 && units->items[unit].video == 0);
}

static void addressed_view(const struct c300x_config *config)
{
    static struct c300x_call_hub hub;
    assert(access("doors.xml", F_OK) != 0);
    FILE *conf = fopen("station.xml", "w");
    assert(conf);
    fputs("<configuratore><setup><vdes><communication><dev>1</dev><address>12</address>"
          "</communication></vdes></setup></configuratore>", conf);
    assert(!fclose(conf));
    c300x_call_hub_init(&hub, config, NULL, NULL);
    c300x_call_hub_frame(&hub, "*8*1#5#4#20*112##");
    const struct c300x_call *view = c300x_calls_current(&hub.calls);
    assert(!strcmp(hub.units.archive, "missing") && view && view->view && view->media_unit_confirmed);
    c300x_call_hub_frame(&hub, "*8*1#5#4#20*12##");
    assert(c300x_calls_current(&hub.calls) == view && !strcmp(view->unit, "20") && !view->media_unit_confirmed);
    c300x_call_hub_frame(&hub, "*8*1#5#2#20*112##");
    assert(c300x_calls_current(&hub.calls) == view && view->media_unit_confirmed);
    assert(!unlink("station.xml"));
    c300x_call_hub_init(&hub, config, NULL, NULL);
    c300x_call_hub_frame(&hub, "*8*1#5#4#20*112##");
    view = c300x_calls_current(&hub.calls);
    assert(!hub.own_where[0] && view && view->view && !view->media_unit_confirmed);
}

static int fake_play(struct c300x_scoped_view *view, int fd, char *reason)
{
    (void)view, (void)fd, (void)reason;
    played++;
    return 1;
}

/* The bus, the SIP leg and the parsed archive are synthetic. 21#2 is
 * visible, while the other entrance at 21#3 is the seventeenth row. */
static void caller_capacity(struct c300x_config *config)
{
    static const struct {
        const char *tail, *frame, *id;
        int video, omitted_seen;
    } cases[] = {
        {"", "*8*9#1#3*21##", "21_2", 0, 0},                        /* complete, exactly 16 */
        {"<ist where='1#3'/>", "*8*9#1#3*21##", "21_2", -1, 0},     /* SIP audio only */
        {"<ist where='1#3'/>", "*8*9#1#4*21##", "21_2", -1, 0},     /* explicit bus video */
        {"<ist where='1#3'/>", "*8*9#1#2*21##", "21_2", -1, 0},     /* explicit bus audio */
        {"<ist where='1#3'/>", "*8*9#1#3*21#2##", "21_2", 0, 0},   /* exact caller */
        {"<ist where='1#3'/>", "*8*9#1#3*21#3##", "21_2", -1, 0},  /* unlisted exact caller */
        {"<ist where='1#3'/>", "*8*9#1#4*22##", "22", 1, 0},        /* unrelated plain address */
        {"", "*8*9#1#4*21##", "21_2", -1, 1},                       /* a bus-learned sibling did not fit */
        {"", "*8*9#1#4*21#2##", "21_2", 1, 1},
        {"", "*8*9#1#4*22##", "22", 1, 16},
        {"", "*8*9#1#4*22##", "22", -1, 17},                       /* even the exclusion list is incomplete */
        {"", "*8*9#1#4*21#2##", "21_2", 1, 17},
    };
    config->video_enabled = 0;
    struct c300x_video *video = c300x_video_create(config, NULL, 0);
    assert(video);
    simulated = video;
    sip_session = 1;
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        struct c300x_station_archive archive;
        static struct c300x_call_hub hub;
        struct sink sink = {0};
        char xml[1024] = "<archive><obj id='10050' cid='10050' dev='2'><ist where='1#2'/><ist where='0'/>";
        size_t used = strlen(xml);
        for (int door = 2; door < 16; door++) {
            size_t remaining = sizeof(xml) - used;
            int written = snprintf(xml + used, remaining, "<ist where='%d'/>", door);
            assert(written >= 0 && (size_t)written < remaining);
            used += (size_t)written;
        }
        size_t remaining = sizeof(xml) - used;
        int written = snprintf(xml + used, remaining, "%s</obj></archive>", cases[i].tail);
        assert(written >= 0 && (size_t)written < remaining);
        station_archive_from_text(&archive, xml, NULL);
        unlink(media);
        c300x_call_hub_init(&hub, config, emit, &sink);
        c300x_outdoor_units_build(&hub.units, &archive, "ok", "20");
        assert(hub.units.count == 16);
        if (cases[i].omitted_seen) {
            for (int j = 0; j < cases[i].omitted_seen; j++) {
                char where[24];
                int changed = 0;
                snprintf(where, sizeof(where), "21#%d", 3 + j);
                assert(c300x_outdoor_units_note_caller(&hub.units, where, &changed) < 0 && !changed);
            }
            c300x_outdoor_units_build(&hub.units, &archive, "ok", "20");
        }
        c300x_call_hub_bind(&hub, &video, NULL);
        char event[256];
        c300x_call_hub_event(&hub, "doorbell.pressed", "{}", event, sizeof(event));
        c300x_call_hub_frame(&hub, cases[i].frame);
        int learned = c300x_unit_media_get(media, cases[i].id);
        if (learned != cases[i].video)
            fprintf(stderr, "%s: %s persisted video=%d, expected %d\n", cases[i].frame, cases[i].id, learned, cases[i].video);
        assert(learned == cases[i].video);
        assert(sink.changed == (learned >= 0));
        if (learned < 0) assert(access(media, F_OK) != 0);
    }
    simulated = NULL;
    c300x_video_destroy(video);
    config->video_enabled = 1;
}

/* A plain archive row remains the legacy target for several qualified bus
 * addresses even with room left in the table. None of those aliases is an
 * exact physical entrance for media. */
static void collapsed_qualifiers(struct c300x_config *config)
{
    const char *archive_xml = "<archive><obj cid='10050' dev='2'><ist where='1'/><ist where='2#4'/></obj></archive>";
    const char *exact_xml = "<archive><obj cid='10050' dev='2'><ist where='1'/><ist where='1#2'/>"
                            "<ist where='2#4'/></obj></archive>";
    const struct { const char *frame, *id; int expected, aliases, exact; } cases[] = {
        {"*8*9#1#2*21##", "21", -1, 2, 0},       /* ambiguous explicit bus audio */
        {"*8*9#1#4*21##", "21", -1, 2, 0},       /* ambiguous explicit bus video */
        {"*8*9#1#3*21##", "21", -1, 2, 0},       /* ambiguous ring SIP audio */
        {"*8*1#5#2#21*11##", "21", -1, 2, 0},    /* station's own audio view */
        {"*8*9#1#4*21#2##", "21", -1, 2, 0},    /* omitted, never an exact match */
        {"*8*9#1#4*21#2##", "21_2", 1, 2, 1},   /* now represented by its exact address */
        {"*8*9#1#3*22##", "22_4", 0, 16, 0},    /* duplicates do not fill the veto list */
        {"*8*9#1#4*22##", "22_4", -1, 17, 0},   /* overflow vetoes plain matches */
        {"*8*9#1#4*22#4##", "22_4", 1, 17, 0},  /* not exact matches */
    };
    config->video_enabled = 0;
    struct c300x_video *video = c300x_video_create(config, NULL, 0);
    assert(video);
    simulated = video;
    sip_session = 1;
    int failures = 0;
    for (size_t i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        struct c300x_station_archive archive;
        static struct c300x_call_hub hub;
        char event[256], frame[64];
        struct sink sink = {0};
        unlink(media);
        c300x_call_hub_init(&hub, config, emit, &sink);
        station_archive_from_text(&archive, archive_xml, NULL);
        c300x_outdoor_units_build(&hub.units, &archive, "ok", "20");
        c300x_call_hub_event(&hub, "doorbell.pressed", "{}", event, sizeof(event));
        for (int j = 0; j < cases[i].aliases; j++) {
            snprintf(frame, sizeof(frame), "*8*9#1#3*21#%d##", 2 + j);
            c300x_call_hub_frame(&hub, frame);
            c300x_call_hub_frame(&hub, frame);
        }
        assert(!strcmp(c300x_calls_current(&hub.calls)->unit, "21"));
        c300x_call_hub_media_closed(&hub, C300X_VIDEO_EVENT_RING, 0);
        assert(hub.units.count == 3 && !sink.changed && access(media, F_OK) != 0);
        if (cases[i].exact) station_archive_from_text(&archive, exact_xml, NULL);
        c300x_outdoor_units_build(&hub.units, &archive, "ok", "20");
        c300x_call_hub_bind(&hub, &video, NULL);
        c300x_call_hub_event(&hub, "doorbell.pressed", "{}", event, sizeof(event));
        strcpy(hub.own_where, "11");
        c300x_call_hub_frame(&hub, cases[i].frame);
        int learned = c300x_unit_media_get(media, cases[i].id);
        if (learned != cases[i].expected || sink.changed != (cases[i].expected >= 0)
            || (cases[i].expected < 0 && access(media, F_OK) == 0)) {
            fprintf(stderr, "%s: %s persisted video=%d, expected %d\n", cases[i].frame, cases[i].id, learned, cases[i].expected);
            failures++;
        }
    }
    assert(failures == 0);
    simulated = NULL;
    c300x_video_destroy(video);
    config->video_enabled = 1;
}

static void ring_backend(struct c300x_config *config)
{
    static struct c300x_call_hub hub;
    char event[256];
    config->video_enabled = 0;
    struct c300x_video *disabled = c300x_video_create(config, NULL, 0), *video;
    assert(disabled);
    unlink(media);
    /* A bus ring can end with no bound backend, a bound NULL slot, or an
     * existing video object whose media bridge has never run. */
    for (int kind = 0; kind < 3; kind++) {
        video = disabled;
        c300x_call_hub_init(&hub, config, NULL, NULL);
        c300x_call_hub_bind(&hub, &video, NULL);
        c300x_call_hub_event(&hub, "doorbell.pressed", "{}", event, sizeof(event));
        c300x_call_hub_event(&hub, "doorbell.view_requested", C300X_VIDEO_EVENT_RING, event, sizeof(event));
        if (kind == 0) c300x_call_hub_bind(&hub, NULL, NULL);
        if (kind == 1) video = NULL;
        c300x_call_hub_media_closed(&hub, C300X_VIDEO_EVENT_RING, 0);
        assert(!c300x_calls_current(&hub.calls));
        c300x_call_hub_event(&hub, "doorbell.pressed", "{}", event, sizeof(event));
        c300x_call_hub_frame(&hub, "*8*9#1#3*20##");
        assert(c300x_unit_media_get(media, "20") == -1);
    }
    simulated = video = disabled;
    c300x_call_hub_init(&hub, config, NULL, NULL);
    c300x_call_hub_bind(&hub, &video, NULL);
    session_at_end = 7;
    c300x_call_hub_event(&hub, "doorbell.pressed", "{}", event, sizeof(event));
    c300x_call_hub_event(&hub, "doorbell.view_requested", C300X_VIDEO_EVENT_RING, event, sizeof(event));
    c300x_call_hub_media_closed(&hub, C300X_VIDEO_EVENT_RING, 0);
    c300x_call_hub_event(&hub, "doorbell.pressed", "{}", event, sizeof(event));
    c300x_call_hub_frame(&hub, "*8*9#1#3*20##");
    assert(c300x_unit_media_get(media, "20") == -1); /* Previous call's SIP leg is still up. */
    sip_session = 0;
    c300x_call_hub_tick(&hub);
    assert(c300x_unit_media_get(media, "20") == -1); /* Zero is not evidence, even after 7 was retired. */
    c300x_call_hub_event(&hub, "doorbell.view_requested", C300X_VIDEO_EVENT_RING, event, sizeof(event));
    c300x_call_hub_media_closed(&hub, C300X_VIDEO_EVENT_RING, 0);
    sip_session = 7;
    c300x_call_hub_event(&hub, "doorbell.pressed", "{}", event, sizeof(event));
    c300x_call_hub_frame(&hub, "*8*9#1#3*20##");
    assert(c300x_unit_media_get(media, "20") == -1); /* An unavailable generation cannot unretire 7. */
    sip_session = 8;
    c300x_call_hub_tick(&hub);
    assert(c300x_unit_media_get(media, "20") == 0); /* This call's actual leg can still identify it. */
    simulated = NULL;
    c300x_video_destroy(disabled);
    config->video_enabled = 1;
}

static int request(struct c300x_scoped_view *view, media_bridge_t *bridge, struct c300x_rtsp_writer *writer,
                   int pair[2], const char *method, const char *uri, const char *transport, char *out, size_t len)
{
    int keep = c300x_scoped_request(view, bridge, writer, pair[0], method, uri, "1", transport, fake_play);
    ssize_t n = read(pair[1], out, len - 1);
    out[n > 0 ? n : 0] = '\0';
    return keep;
}

static void view(const struct c300x_config *config, int video, int audio_only)
{
    static media_bridge_t bridge;
    struct c300x_scoped_view scoped = {.owner = 7};
    struct c300x_rtsp_writer *writer = c300x_rtsp_writer_create();
    char out[4096];
    const char *uri = "rtsp://127.0.0.1/outdoor-units/20/video";
    int pair[2];

    unlink(media);
    if (video >= 0) assert(c300x_unit_media_learn(media, "20", video));
    memset(&bridge, 0, sizeof(bridge));
    pthread_mutex_init(&bridge.mutex, NULL);
    bridge.config = config;
    played = 0;
    assert(writer && socketpair(AF_UNIX, SOCK_STREAM, 0, pair) == 0);
    request(&scoped, &bridge, writer, pair, "DESCRIBE", uri, "", out, sizeof(out));
    assert(strstr(out, "RTSP/1.0 200") && scoped.audio_only == audio_only && !strcmp(scoped.unit, "20"));
    assert((strstr(out, "m=video") == NULL) == audio_only && strstr(out, "streamid=0") && strstr(out, "streamid=2"));
    request(&scoped, &bridge, writer, pair, "SETUP", "rtsp://127.0.0.1/outdoor-units/20/video/streamid=1",
            "RTP/AVP/TCP;unicast;interleaved=0-1", out, sizeof(out));
    assert((strstr(out, "RTSP/1.0 200") == NULL) == audio_only);
    request(&scoped, &bridge, writer, pair, "SETUP", "rtsp://127.0.0.1/outdoor-units/20/video/streamid=0",
            "RTP/AVP/TCP;unicast;interleaved=2-3", out, sizeof(out));
    assert(strstr(out, "RTSP/1.0 200"));
    request(&scoped, &bridge, writer, pair, "PLAY", uri, "", out, sizeof(out));
    assert(strstr(out, "RTSP/1.0 200") && played == 1);
    close(pair[0]);
    close(pair[1]);
    c300x_rtsp_writer_release(writer);
}

static void answers(void)
{
    const char *audio =
        "SIP/2.0 200 Ok\r\nCSeq: 21 INVITE\r\n\r\nv=0\r\nc=IN IP4 127.0.0.1\r\n"
        "m=audio 7078 RTP/SAVP 98 100\r\na=rtpmap:98 speex/8000\r\n"
        "a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA\r\n";
    const char *video =
        "m=video 9078 RTP/SAVP 98\r\na=rtpmap:98 H264/90000\r\n"
        "a=crypto:1 AES_CM_128_HMAC_SHA1_80 inline:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA\r\n";
    char sdp[1024];

    snprintf(sdp, sizeof(sdp), "%s%s", audio, video);
    assert(c300x_scoped_answer(sdp) == 1);
    /* liblinphone 3.12 declines a stream the station did not enable with port 0. */
    snprintf(sdp, sizeof(sdp), "%sm=video 0 RTP/SAVP 0\r\na=inactive\r\n", audio);
    assert(c300x_scoped_answer(sdp) == 2);
    /* The copy that reaches the agent through the station's proxy has no a=inactive (tester, 1.7.x). */
    snprintf(sdp, sizeof(sdp), "%sm=video 0 RTP/SAVP 0\r\n", audio);
    assert(c300x_scoped_answer(sdp) == 2);
    assert(c300x_scoped_answer(audio) == 2);
    /* Without the audio's key nothing goes. */
    snprintf(sdp, sizeof(sdp), "SIP/2.0 200 Ok\r\n\r\nm=audio 7078 RTP/SAVP 98\r\nm=video 0 RTP/SAVP 0\r\n");
    assert(c300x_scoped_answer(sdp) == 0);
    snprintf(sdp, sizeof(sdp), "%sm=video 9078 RTP/SAVP 98\r\na=rtpmap:98 H264/90000\r\n", audio);
    assert(c300x_scoped_answer(sdp) == 0);
}

int main(void)
{
    static struct c300x_config config;
    snprintf(dir, sizeof(dir), "%s/unit-media-XXXXXX", getenv("TMPDIR") ? getenv("TMPDIR") : "/var/tmp");
    assert(mkdtemp(dir));
    snprintf(media, sizeof(media), "%s/" C300X_UNIT_MEDIA_FILE, dir);
    snprintf(config.config_path, sizeof(config.config_path), "%s/config.json", dir);
    snprintf(config.video_sip_devaddr, sizeof(config.video_sip_devaddr), "20");
    config.video_enabled = 1;

    frames();
    store();
    hub(&config);
    addressed_view(&config);
    ring_backend(&config);
    caller_capacity(&config);
    collapsed_qualifiers(&config);
    answers();
    view(&config, -1, 0);
    view(&config, 1, 0);
    view(&config, 0, 1);
    unlink(media);
    for (const char *const *name = (const char *const[]){"outdoor-units-seen", "outdoor-units-doors", NULL}; *name; name++) {
        char path[320];
        snprintf(path, sizeof(path), "%s/%s", dir, *name);
        unlink(path);
    }
    assert(rmdir(dir) == 0);
    puts("ok");
    return 0;
}
