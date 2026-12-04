/* An outdoor unit without a camera: what the agent learns of it. The layout
 * is a tester's C300X 1.7.x: units at 20, 21 and 23, where 23 ("Scala A")
 * has no camera. */
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "../src/c300x_agent.h"
#include "../src/http_calls.h"
#include "../src/outdoor_units.h"
#include "../src/unit_media.h"

static char dir[128], media[300];

static void frames(void)
{
    char where[C300X_UNIT_WHERE_LEN];
    int video = -1;

    assert(c300x_unit_media_frame("*8*9#1#2*23##", &video, where, sizeof(where)) && video == 0 && !strcmp(where, "23"));
    assert(c300x_unit_media_frame("*8*9#1#4*20#2##", &video, where, sizeof(where)) && video == 1
           && !strcmp(where, "20#2"));
    /* The tester's view of 23: *8*1#5#2#23*112## and *8*9#5#2*23##. */
    assert(c300x_unit_media_frame("*8*9#5#2*23##", &video, where, sizeof(where)) && video == 0);
    assert(c300x_unit_media_frame("*8*1#5#2#23*112##", &video, where, sizeof(where)) && video == 0
           && !strcmp(where, "23"));
    /* A view's mode 4 is the station's request; the ring frame's 21 is a literal. */
    assert(!c300x_unit_media_frame("*8*9#5#4*20##", &video, where, sizeof(where)));
    assert(!c300x_unit_media_frame("*8*1#5#4#20*11##", &video, where, sizeof(where)));
    assert(!c300x_unit_media_frame("*8*1#1#4#21*11##", &video, where, sizeof(where)));
    /* The display's channel and the app's call are no unit. */
    assert(!c300x_unit_media_frame("*8*1#15#2*11##", &video, where, sizeof(where)));
    assert(!c300x_unit_media_frame("*8*9#6#2*11##", &video, where, sizeof(where)));
    assert(!c300x_unit_media_frame("*8*9#1#3*21##", &video, where, sizeof(where)));
    assert(!c300x_unit_media_frame("*8*9#1#2*##", &video, where, sizeof(where)));
}

static void store(void)
{
    struct c300x_outdoor_units units;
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

    unlink(media);
    c300x_call_hub_init(&hub, config, emit, &sink);
    assert(!strcmp(hub.media_path, media));
    /* The audio unit rings: its caller frame says mode 2. */
    c300x_call_hub_frame(&hub, "*8*1#1#2#23*11##");
    c300x_call_hub_frame(&hub, "*8*9#1#2*23##");
    assert(c300x_unit_media_get(media, "23") == 0 && sink.changed >= 1);
    int before = sink.changed;
    c300x_call_hub_frame(&hub, "*8*9#1#2*23##");
    assert(sink.changed == before);
    /* The default unit with a camera. */
    c300x_call_hub_frame(&hub, "*8*9#1#4*20##");
    assert(c300x_unit_media_get(media, "20") == 1);
    const struct c300x_outdoor_units *units = c300x_call_hub_load_units(&hub);
    int unit = c300x_outdoor_units_find_id(units, "23");
    assert(unit >= 0 && units->items[unit].video == 0);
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
