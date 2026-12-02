#include "media_default_route.h"
#include "archive_xml.h"
#include "c300x_agent.h"
#include "media_unit.h"
#include "station_inventory.h"
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

struct default_reader {
    const char *dial, *expected;
    int depth, matched, invalid;
    unsigned seen;
    char value[C300X_UNIT_WHERE_LEN + 8];
    size_t used;
};

static void start(void *ctx, const char *tag, const char **attrs)
{
    static const char *const path[] = {"configuratore", "setup", "vdes", "communication", "p_default"};
    struct default_reader *r = ctx;
    (void)attrs;
    ++r->depth;
    if (r->expected) { r->invalid = 1; return; }
    if (r->depth != r->matched + 1) return;
    unsigned bit;
    if (r->matched < 5 && !strcmp(path[r->matched], tag)) {
        bit = 1u << r->matched++;
    } else if (r->matched == 5 && (!strcmp(tag, "dev") || !strcmp(tag, "address"))) {
        int dev = !strcmp(tag, "dev");
        bit = dev ? 32 : 64;
        r->expected = dev ? "2" : r->dial + 1;
        r->used = 0;
    } else return;
    if (r->seen & bit) r->invalid = 1;
    r->seen |= bit;
}

static void chars(void *ctx, const char *text, int n)
{
    struct default_reader *r = ctx;
    if (!r->expected) return;
    if (n < 0 || (size_t)n >= sizeof(r->value) - r->used) { r->invalid = 1; return; }
    memcpy(r->value + r->used, text, (size_t)n);
    r->used += (size_t)n;
}

static void end(void *ctx, const char *tag)
{
    struct default_reader *r = ctx;
    (void)tag;
    if (r->expected && r->depth == 6) {
        while (r->used && isspace((unsigned char)r->value[r->used-1])) r->used--;
        r->value[r->used] = 0;
        if (strcmp(r->value + strspn(r->value, " \t\n\r"), r->expected)) r->invalid = 1;
        r->expected = NULL;
    }
    if (r->matched == r->depth--) r->matched--;
}

static int declared_default(const char *dial)
{
    const char *state;
    size_t len;
    char *xml = c300x_station_verified_text(C300X_CONF_XML_PATH, 128 * 1024, &len, &state);
    if (!xml) return 0;
    struct default_reader r = {.dial = dial};
    int ok = c300x_archive_xml_with_text(xml, (int)len, &r, start, end, chars) == 1 && r.seen == 127 && !r.invalid;
    free(xml);
    return ok;
}

/* The display inventory can coalesce a persisted plain ID with today's
 * archive default. Check the original learned addresses before dialing it. */
static int seen_consistent(const struct c300x_config *config, const char *dial, const char *where)
{
    char path[C300X_UNIT_PATH_LEN];
    c300x_unit_state_path(config, "outdoor-units-seen", path, sizeof(path));
    if (!path[0]) return 0;
    const char *state;
    size_t len;
    char *text = c300x_station_verified_text(path, 4096, &len, &state);
    if (!text) return !strcmp(state, "missing");
    int ok = !memchr(text, 0, len);
    char *save = NULL;
    size_t n = strlen(dial);
    for (char *line = strtok_r(text, "\n", &save); ok && line; line = strtok_r(NULL, "\n", &save)) {
        char id[C300X_UNIT_WHERE_LEN], address[C300X_UNIT_WHERE_LEN], extra;
        ok = sscanf(line, "%23s %23s %c", id, address, &extra) == 2 && c300x_unit_where_valid(address);
        if (ok && (!strcmp(id, dial) || (!strncmp(address, dial, n) && (!address[n] || address[n] == '#'))))
            ok = !strcmp(address, where);
    }
    free(text);
    return ok;
}

const char *c300x_unit_stream_dial(const struct c300x_config *config, const struct c300x_outdoor_units *units,
                                  int index)
{
    if (!config || !c300x_outdoor_unit_stream_supported(units, index, config->video_enabled)) return NULL;
    const struct c300x_outdoor_unit *unit = &units->items[index];
    if (!strcmp(unit->source, "default")) {
        char configured[C300X_UNIT_WHERE_LEN], declared[C300X_UNIT_WHERE_LEN];
        c300x_unit_id_from_where(config->video_sip_devaddr, configured, sizeof(configured));
        if (!strcmp(unit->id, configured)) return unit->where;
        /* A different synthetic default must be a real conf.xml declaration. */
        strcpy(declared, unit->id);
        for (char *p = declared; *p; p++) if (*p == '_') *p = '#';
        return c300x_media_devaddr_valid(declared) && declared_default(declared) ? unit->where : NULL;
    }
    if (index != units->default_index || strcmp(unit->source, "archive") || !strchr(unit->where, '#')
        || strcmp(unit->id, unit->action_where)) return unit->where;
    const char *dial = config->video_sip_devaddr;
    const char *base = unit->id;
    if ((strcmp(dial, base) && strcmp(dial, unit->where)) || !c300x_media_devaddr_valid(base)) return NULL;
    for (int i = 0; i < units->count; i++)
        if (i != index && !strcmp(units->items[i].action_where, base)) return NULL;
    return declared_default(base) && c300x_inventory_unique_video(unit->where, base)
        && seen_consistent(config, base, unit->where) ? dial : NULL;
}
