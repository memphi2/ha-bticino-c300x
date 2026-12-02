/* The running view's source: exactly one fixed path shows it, else none. */
#include "../src/media_view_source.h"

#include "../src/camera_catalog.h"
#include "../src/media_default_route.h"
#include "../src/media_unit.h"
#include "../src/outdoor_units.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static const char *unit_wheres[4];
static const char *unit_dials[4];
static const char *camera_ids[4];
static int joins;

int c300x_media_target_decode(const char *key, char *where, size_t len)
{
    int tvcc = !strncmp(key, "tvcc_", 5);
    const char *s = key + (tvcc ? 5 : !strncmp(key, "vde_camera_", 11) ? 11 : 0);
    snprintf(where, len, "%s", s);
    return tvcc;
}

int c300x_media_devaddr_valid(const char *devaddr) { return devaddr && devaddr[0]; }

void c300x_outdoor_units_load(struct c300x_outdoor_units *units, const char *archive_path, const char *conf_path,
                              const char *fallback_devaddr, const char *default_lock)
{
    (void)archive_path; (void)conf_path; (void)fallback_devaddr; (void)default_lock;
    for (units->count = 0; units->count < 4 && unit_wheres[units->count]; ++units->count) {
        struct c300x_outdoor_unit *u = &units->items[units->count];
        snprintf(u->where, sizeof(u->where), "%s", unit_wheres[units->count]);
        snprintf(u->id, sizeof(u->id), "%s", unit_wheres[units->count]);
    }
}

void c300x_unit_state_path(const struct c300x_config *config, const char *name, char *out, size_t out_len)
{
    (void)config; (void)name;
    snprintf(out, out_len, "%s", "");
}

void c300x_outdoor_units_load_seen(struct c300x_outdoor_units *units, const char *path) { (void)units; (void)path; }

const char *c300x_unit_stream_dial(const struct c300x_config *config, const struct c300x_outdoor_units *units,
                                   int index)
{
    (void)config; (void)units;
    return unit_dials[index];
}

int c300x_camera_firmware_supported(void) { return 1; }

int c300x_camera_catalog_refresh(struct c300x_camera_catalog *catalog, int force)
{
    (void)force;
    for (catalog->count = 0; catalog->count < 4 && camera_ids[catalog->count]; ++catalog->count) {
        struct c300x_camera_item *item = &catalog->items[catalog->count];
        snprintf(item->id, sizeof(item->id), "%s", camera_ids[catalog->count]);
        c300x_media_target_decode(item->id, item->where, sizeof(item->where));
    }
    return 1;
}

static void expect(const char *dial, int tvcc, const char *json)
{
    static struct c300x_config config;
    struct c300x_video_status status;
    char out[256];
    memset(&status, 0, sizeof(status));
    config.video_enabled = 1;
    status.view_running = 1;
    status.view_fixed = 1;
    status.view_station_joins = joins;
    snprintf(status.view.dial, sizeof(status.view.dial), "%s", dial);
    status.view.tvcc = tvcc;
    assert(c300x_view_source_json(&config, &status, out, sizeof(out)));
    if (strcmp(out, json)) fprintf(stderr, "%s %d: %s\n", dial, tvcc, out);
    assert(!strcmp(out, json));
}

int main(void)
{
    unit_wheres[0] = "20"; unit_dials[0] = "20";
    unit_wheres[1] = "21"; unit_dials[1] = "21";
    camera_ids[0] = "tvcc_21_2";
    camera_ids[1] = "vde_camera_24";
    expect("21", 0, "{\"source\":\"/outdoor-units/21/video\",\"fixed\":true,\"station_joins\":false}");
    expect("21_2", 1, "{\"source\":\"/cameras/tvcc_21_2/video\",\"fixed\":true,\"station_joins\":false}");
    expect("24", 0, "{\"source\":\"/cameras/vde_camera_24/video\",\"fixed\":true,\"station_joins\":false}");
    expect("25", 0, "{\"source\":null,\"fixed\":true,\"station_joins\":false}");
    joins = 1;
    expect("20", 0, "{\"source\":\"/outdoor-units/20/video\",\"fixed\":true,\"station_joins\":true}");
    joins = 0;
    /* Two units dial the same address: no fixed path is named, so a start of
     * either takes the view over instead of guessing which one it shows. */
    unit_dials[1] = "20";
    expect("20", 0, "{\"source\":null,\"fixed\":true,\"station_joins\":false}");
    unit_dials[1] = "21";
    /* A unit and a camera show the same view. */
    unit_wheres[2] = "24"; unit_dials[2] = "24";
    expect("24", 0, "{\"source\":null,\"fixed\":true,\"station_joins\":false}");
    return 0;
}
